"""Reponses d'erreur documentees dans OpenAPI."""

SOURCE_UNAVAILABLE = {
    503: {
        "description": "Source de donnees absente, illisible ou mal formee",
        "content": {"application/json": {"example": {"detail": "source unavailable"}}},
    }
}

NOT_READY = {
    503: {
        "description": "L'API ne peut pas lire une source de donnees valide",
        "content": {"application/json": {"example": {"status": "not_ready"}}},
    }
}
