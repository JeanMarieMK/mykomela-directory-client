class DirectoryError(Exception):
    """Base des erreurs publiques, sans contenu de requête ou de réponse."""

class InvalidSearch(DirectoryError, ValueError):
    pass

class DirectoryUnavailable(DirectoryError):
    pass

class DirectoryTimeout(DirectoryUnavailable):
    pass

class InvalidResponse(DirectoryError):
    pass

class RateLimited(DirectoryUnavailable):
    def __init__(self, retry_after: str | None = None):
        super().__init__('Quota de recherche atteint. Réessayez ultérieurement.')
        self.retry_after = retry_after
