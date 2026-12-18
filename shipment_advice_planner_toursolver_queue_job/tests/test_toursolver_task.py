# Copyright 2026 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import fields

from odoo.addons.queue_job.exception import RetryableJobError
from odoo.addons.queue_job.tests.common import trap_jobs
from odoo.addons.shipment_advice_planner_toursolver.exceptions import (
    ToursolverTemporaryError,
)
from odoo.addons.shipment_advice_planner_toursolver.tests.common import (
    TestShipmentAdvicePlannerToursolverCommon,
)


class TestToursolverTaskQueueJob(TestShipmentAdvicePlannerToursolverCommon):
    def setUp(self):
        super().setUp()
        self.task = self._create_task()
        self.task.write({"task_id": "fake_task_id", "toursolver_status": "running"})
        # as processed by a queue job
        self.job_task = self.task.with_context(job_uuid="fake")
        self.backend = self.task.toursolver_backend_id
        self.backend_class = type(self.backend)
        self.user_class = type(self.env.user)

    def _check_status(self, optimize_status):
        with patch.object(
            self.backend_class,
            "_api_status",
            return_value={"status": "OK", "optimizeStatus": optimize_status},
        ):
            self.job_task._check_optimization_status()

    def test_delay_optimization(self):
        """The status is first checked when the optimization duration has
        elapsed"""
        self.backend.duration = 120
        with trap_jobs() as trap, freeze_time("2026-12-18 10:00:00"):
            self.task._delay_optimization()
        jobs = {job.method_name: job for job in trap.enqueued_jobs}
        self.assertEqual(
            set(jobs),
            {
                "_send_optimization_request",
                "_check_optimization_status",
                "_fetch_optimization_result",
            },
        )
        self.assertEqual(
            jobs["_check_optimization_status"].eta,
            fields.Datetime.to_datetime("2026-12-18 10:02:05"),
        )
        self.assertFalse(jobs["_send_optimization_request"].eta)

    def test_status_not_checked_during_optimization(self):
        """The status is first checked when the optimization duration has
        elapsed"""
        self.backend.duration = 120
        submission_date = fields.Datetime.now()
        self.task.submission_date = submission_date
        with freeze_time(submission_date + timedelta(seconds=30)), patch.object(
            self.backend_class, "_api_status"
        ) as status, self.assertRaises(RetryableJobError) as error:
            self.job_task._check_optimization_status()
        status.assert_not_called()
        self.assertEqual(error.exception.seconds, 95)
        self.assertTrue(error.exception.ignore_retry)
        # then every few seconds
        with freeze_time(submission_date + timedelta(seconds=126)), self.assertRaises(
            RetryableJobError
        ) as error:
            self._check_status("running")
        self.assertEqual(error.exception.seconds, 5)

    def test_status_checked_by_user_during_optimization(self):
        self.backend.duration = 120
        self.task.submission_date = fields.Datetime.now()
        with patch.object(
            self.backend_class,
            "_api_status",
            return_value={"status": "OK", "optimizeStatus": "running"},
        ) as status:
            self.task.button_check_status()
        status.assert_called_once()

    def test_status_retry(self):
        with self.assertRaises(RetryableJobError) as error:
            self._check_status("running")
        self.assertEqual(error.exception.seconds, 5)

    def test_status_retry_pushed_result(self):
        with patch.object(
            type(self.task), "_is_result_pushed", return_value=True
        ), self.assertRaises(RetryableJobError) as error:
            self._check_status("running")
        self.assertEqual(error.exception.seconds, 60)

    def test_status_outside_job(self):
        """A user checking the status of a running task isn't bothered"""
        with patch.object(
            self.backend_class,
            "_api_status",
            return_value={"status": "OK", "optimizeStatus": "running"},
        ):
            self.task.button_check_status()
        self.assertEqual(self.task.state, "in_progress")

    def test_temporary_error_in_job(self):
        """The job is retried after the delay requested by TourSolver"""
        error = ToursolverTemporaryError("Too many requests", retry_after=120)
        task = self.job_task
        with patch.object(self.backend_class, "_api_status", side_effect=error):
            with self.assertRaises(RetryableJobError) as retry:
                task._check_optimization_status()
        self.assertEqual(retry.exception.seconds, 120)
        self.assertFalse(retry.exception.ignore_retry)
        # Without delay, the retry pattern of the job function applies
        error.retry_after = None
        with patch.object(self.backend_class, "_api_tours_result", side_effect=error):
            self.task.toursolver_status = "terminated"
            with self.assertRaises(RetryableJobError) as retry:
                task._fetch_optimization_result()
        self.assertIsNone(retry.exception.seconds)

    def test_temporary_error_outside_job(self):
        """A user checking the status only sees the error"""
        error = ToursolverTemporaryError("Too many requests")
        with patch.object(self.backend_class, "_api_tours_result", side_effect=error):
            self.task.toursolver_status = "terminated"
            self.task.button_fetch_result()
        self.assertEqual(self.task.state, "success")
        self.assertEqual(self.task.toursolver_error_message, "Too many requests")

    def test_result_pushed_before_status_check(self):
        with patch.object(
            self.user_class, "notify_success"
        ) as notify, self._patch_status():
            self.task._apply_optimization_result(self._fake_tours_result(self.task))
        self.assertEqual(self.task.state, "done")
        notify.assert_called_once()
        # the jobs of the chain do nothing
        with patch.object(self.backend_class, "_api_status") as status, patch.object(
            self.backend_class, "_api_tours_result"
        ) as tours_result:
            self.task._check_optimization_status()
            self.task._fetch_optimization_result()
        status.assert_not_called()
        tours_result.assert_not_called()

    def test_no_notification_on_sync(self):
        with self._patch_status():
            self.task._apply_optimization_result(self._fake_tours_result(self.task))
        with patch.object(self.user_class, "notify_success") as notify:
            self.task._apply_optimization_result(self._fake_tours_result(self.task))
        notify.assert_not_called()
