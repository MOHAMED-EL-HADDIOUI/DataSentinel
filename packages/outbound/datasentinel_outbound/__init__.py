"""Outbound transport adapters implementing application ports."""

from datasentinel_outbound.http import HttpOutboundClient, PinnedNetworkBackend
from datasentinel_outbound.smtp import SmtpEmailSender

__all__ = ["HttpOutboundClient", "PinnedNetworkBackend", "SmtpEmailSender"]
