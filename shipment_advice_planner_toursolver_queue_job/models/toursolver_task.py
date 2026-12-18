# Copyright 2023 ACSONE SA/NV
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import math
from datetime import timedelta

from odoo import _, models
from odoo.exceptions import UserError

from odoo.addons.queue_job.exception import RetryableJobError

# Delay between 2 status checks once the optimization duration has elapsed,
# in seconds
STATUS_RETRY_DELAY = 5
# When the result is pushed by TourSolver (e.g. to a webhook), the status is
# only checked as a fallback
STATUS_RETRY_DELAY_PUSHED_RESULT = 60
# Number of retries of a job failing because of temporary errors of
# TourSolver (throttling, unavailability), see the retry pattern of the jobs
MAX_RETRIES = 10


class ToursolverTask(models.Model):

    _inherit = "toursolver.task"

    def _delay_optimization(self):
        self.ensure_one()
        send_request_job = self._enqueue_send_optimization_request()
        check_status_job = self._enqueue_check_optimization_status()
        fetch_result_job = self._enqueue_fetch_optimization_result()
        send_request_job.on_done(check_status_job.on_done(fetch_result_job)).delay()
        self.env.user.notify_info(
            message=_(
                "TourSolver task '%(task)s' is being processed in background."
                " You will be notified once it's done.",
                task=self.name,
            ),
            sticky=False,
        )

    def _enqueue_send_optimization_request(self, **job_options):
        """Return the job sending the optimization request (not delayed)

        :param job_options: options of the job (priority, eta, ...)
        """
        self.ensure_one()
        job_options = job_options.copy()
        job_options.setdefault("max_retries", MAX_RETRIES)
        job_options.setdefault(
            "description",
            _("Send the TourSolver optimization request of %(task)s", task=self.name),
        )
        return self.delayable(**job_options)._send_optimization_request()

    def _enqueue_check_optimization_status(self, **job_options):
        """Return the job checking the status of the optimization (not
        delayed)

        By default, it's planned once TourSolver can have finished the
        optimization.

        :param job_options: options of the job (priority, eta, ...)
        """
        self.ensure_one()
        job_options = job_options.copy()
        job_options.setdefault("max_retries", MAX_RETRIES)
        job_options.setdefault("eta", timedelta(seconds=self._get_optimization_time()))
        job_options.setdefault(
            "description",
            _(
                "Check the status of the TourSolver optimization of %(task)s",
                task=self.name,
            ),
        )
        return self.delayable(**job_options)._check_optimization_status()

    def _enqueue_fetch_optimization_result(self, **job_options):
        """Return the job fetching the result of the optimization (not
        delayed)

        :param job_options: options of the job (priority, eta, ...)
        """
        self.ensure_one()
        job_options = job_options.copy()
        job_options.setdefault("max_retries", MAX_RETRIES)
        job_options.setdefault(
            "description",
            _(
                "Fetch the result of the TourSolver optimization of %(task)s",
                task=self.name,
            ),
        )
        return self.delayable(**job_options)._fetch_optimization_result()

    def _get_status_check_delay(self):
        if self._is_result_pushed():
            return STATUS_RETRY_DELAY_PUSHED_RESULT
        return STATUS_RETRY_DELAY

    def _is_running_in_job(self):
        """Whether the task is processed by a queue job.

        Only a job may be retried: a user calling the same methods (e.g. by
        clicking a button) gets the state of the task.
        """
        return bool(self.env.context.get("job_uuid"))

    def _on_temporary_error(self, error):
        res = super()._on_temporary_error(error)
        if self._is_running_in_job():
            # Retry the job, after the delay requested by TourSolver if any,
            # otherwise according to the retry pattern of the job function
            raise RetryableJobError(str(error.args[0]), seconds=error.retry_after)
        return res

    def _check_optimization_status(self):
        remaining = self._get_remaining_optimization_time()
        if self._is_running_in_job() and self.state == "in_progress" and remaining:
            # The job is delayed until the optimization duration has elapsed;
            # it may still start too early when the request has been sent
            # late (e.g. busy channel): wait for the end of the optimization
            # without calling the API
            raise RetryableJobError(
                "The optimization is not over yet",
                seconds=math.ceil(remaining),
                ignore_retry=True,
            )
        res = super()._check_optimization_status()
        if not self._is_running_in_job():
            return res
        if not self.task_id:
            raise UserError(_("TourSolver taskID is null"))
        if self.state == "in_progress":
            raise RetryableJobError(
                "The result is not ready yet",
                seconds=self._get_status_check_delay(),
                ignore_retry=True,
            )
        return res

    def _apply_optimization_result(self, result):
        # The result is either polled by a job or pushed to a webhook
        first_processing = self.state in ("in_progress", "success")
        res = super()._apply_optimization_result(result)
        if first_processing and self.state == "done":
            self.create_uid.notify_success(
                message=_(
                    "TourSolver task '%(task)s' process finished with success."
                    " Shipment advices are created.",
                    task=self.name,
                ),
                sticky=False,
            )
        return res

    def _mark_failed(self, error_msg):
        res = super()._mark_failed(error_msg)
        self.create_uid.notify_danger(
            message=_(
                "TourSolver task '%(task)s' process failed."
                " Please check the task for more details.",
                task=self.name,
            ),
            sticky=False,
        )
        return res
