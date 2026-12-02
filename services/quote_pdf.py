"""
PDF generation for a quotation — server-side, plain-Python (no JavaScript libraries).

For MVP the Next.js API route handles PDF via @react-pdf/renderer. This module is a
stub that raises NotImplementedError; it exists so the FastAPI /pdf endpoint can be
wired up and so the mobile app can call it later.

When the mobile app needs PDF from FastAPI directly, replace the stub with a real
implementation using reportlab (pure-Python, no system dependencies):

    pip install reportlab

See docs/quotations-consumer-spec.md §15 for the choice rationale.
"""

from models.quotation import Quotation


def build_pdf_bytes(quote: Quotation, tenant_name: str = "") -> bytes:
    """Return raw PDF bytes for the given quote.

    Not implemented for MVP — the Next.js API route handles PDF generation.
    Raise NotImplementedError so the route returns a clear 501.
    """
    raise NotImplementedError(
        "Server-side PDF generation is not implemented for MVP. "
        "Use the Next.js API route (/api/quotations/[id]/pdf) to generate the PDF."
    )
