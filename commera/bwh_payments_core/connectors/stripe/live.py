import stripe

from commera.bwh_payments_core.connectors.stripe.base import BaseStripeClient, StripeCheckoutSession, StripeRefund


class LiveStripeClient(BaseStripeClient):
	def __init__(self, api_key: str):
		# Per instance, never the module-level `stripe.api_key`, so two accounts cannot clobber each other.
		self.client = stripe.StripeClient(api_key)
		# Stripe SDK 12+ namespaces resources under `.v1`; SDK 10 (pinned by frappe/payments) puts them on `StripeClient`.
		self.api = getattr(self.client, "v1", self.client)

	def create_checkout_session(self, params: dict) -> StripeCheckoutSession:
		return parse_session(self.api.checkout.sessions.create(params))

	def retrieve_checkout_session(self, session_id: str) -> StripeCheckoutSession:
		return parse_session(self.api.checkout.sessions.retrieve(session_id))

	def expire_checkout_session(self, session_id: str) -> StripeCheckoutSession:
		return parse_session(self.api.checkout.sessions.expire(session_id))

	def create_refund(self, params: dict) -> StripeRefund:
		return StripeRefund.model_validate(self.api.refunds.create(params), from_attributes=True)

	def retrieve_refund(self, refund_id: str) -> StripeRefund:
		return StripeRefund.model_validate(self.api.refunds.retrieve(refund_id), from_attributes=True)


def parse_session(session) -> StripeCheckoutSession:
	# StripeObject is attribute-based, not a dict, since SDK 15.
	return StripeCheckoutSession.model_validate(session, from_attributes=True)
