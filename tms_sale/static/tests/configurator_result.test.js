import {describe, expect, test} from "@odoo/hoot";
import {configuratorResult} from "@tms_sale/js/sale_order_line_product_field.esm";

describe("tms_sale configurator close", () => {
    const configuration = {tms_origin_id: false, tms_route_flag: false};

    test("a saved configuration is returned", () => {
        expect(
            configuratorResult({tripConfiguration: configuration}, "tripConfiguration")
        ).toBe(configuration);
    });

    test("the dialog's close button or Escape is a cancel", () => {
        // What the dialog service hands to onClose on dismiss.
        expect(configuratorResult({dismiss: true}, "tripConfiguration")).toBe(null);
        expect(configuratorResult({dismiss: true}, "ticketConfiguration")).toBe(null);
    });

    test("the Cancel button and a bare close are a cancel", () => {
        expect(configuratorResult({special: true}, "tripConfiguration")).toBe(null);
        expect(configuratorResult(undefined, "tripConfiguration")).toBe(null);
        expect(configuratorResult({}, "ticketConfiguration")).toBe(null);
    });
});
