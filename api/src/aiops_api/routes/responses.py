"""Reponses d'erreur documentees dans OpenAPI."""

SOURCE_UNAVAILABLE = {
    503: {
        "description": (
            "Source de donnees absente, illisible ou mal formee, "
            "ou jeton du role non configure (jamais ouvert par defaut)"
        ),
        "content": {"application/json": {"example": {"detail": "source unavailable"}}},
    }
}

# Routes protegees par jeton (issue #28).
AUTH_ERRORS = {
    401: {
        "description": "Jeton absent, mal forme ou inconnu",
        "content": {"application/json": {"example": {"detail": "invalid token"}}},
        "headers": {"WWW-Authenticate": {"description": "Bearer", "schema": {"type": "string"}}},
    },
    403: {
        "description": "Jeton valide mais d'un autre role",
        "content": {"application/json": {"example": {"detail": "token not allowed for this route"}}},
    },
}

NOT_READY = {
    503: {
        "description": "L'API ne peut pas lire une source de donnees valide",
        "content": {"application/json": {"example": {"status": "not_ready"}}},
    }
}
