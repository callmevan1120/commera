frappe.ui.form.on("Gateway Payment Request", {
	refresh(frm) {
		if (
			frm.doc.frc_midtrans_user &&
			frm.doc.status === "Paid" &&
			frm.doc.ref_doctype === "Quotation" &&
			frappe.user.has_role(["System Manager", "Accounts Manager"])
		) {
			frm.add_custom_button(__("Retry Sales Order"), async () => {
				await frappe.call({
					method: "commera.api.payment_hooks.retry_frc_midtrans_order",
					args: { payment_request: frm.doc.name },
					freeze: true,
				});
				frappe.show_alert(__("Sales Order retry queued."));
			});
		}
	},
});
