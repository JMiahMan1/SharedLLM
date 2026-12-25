"""Frameo picture frame service.

Sends family pictures to a Frameo digital frame through the ``unframeo``
client.  This service owns frame pairing state and a small retry queue; the
gateway is the only caller.
"""
