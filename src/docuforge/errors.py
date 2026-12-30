"""Application errors. Messages are shown to users, so they never contain document text."""


class DocuForgeError(Exception):
    """Base class for every error this application raises on purpose."""


class InvalidFileError(DocuForgeError):
    """The uploaded file cannot be read. The user can fix this, so a retry will not help."""


class RenderError(DocuForgeError):
    """The output file cannot be made from this document."""
