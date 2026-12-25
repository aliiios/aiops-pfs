"""Connexions PostgreSQL robustes aux coupures reseau SILENCIEUSES (paquets perdus, sans RST/FIN).

Sans reglage, une connexion TCP coupee en silence n'est detectee :
- par le client qu'apres ~15 min (retransmissions Linux) : la requete du worker reste bloquee ;
- par le serveur qu'apres ~2 h (keepalive par defaut) : la session morte GARDE le verrou du worker
  (pg_advisory_lock), donc le worker reconnecte reste en "standby" pendant ce temps.

On regle donc les deux cotes, pour cette connexion seulement :
- client (libpq)        : keepalive + tcp_user_timeout -> erreur en ~30 s ;
- serveur (options -c)  : memes reglages pour la session -> session morte fermee et verrou libere en ~1 min ;
- statement_timeout     : aucune requete ne peut bloquer indefiniment.
Les valeurs deja presentes dans l'adresse de connexion (conninfo) sont conservees et gardent la priorite.
"""

from psycopg.conninfo import conninfo_to_dict, make_conninfo

CLIENT_TCP = {
    "keepalives": 1,
    "keepalives_idle": 10,       # s sans trafic avant le 1er sondage
    "keepalives_interval": 5,    # s entre deux sondages
    "keepalives_count": 3,       # sondages sans reponse avant de declarer la connexion morte
    "tcp_user_timeout": 30000,   # ms : donnees envoyees restees sans accuse de reception
}
SERVER_TCP = (
    "-c tcp_keepalives_idle=30 -c tcp_keepalives_interval=10 "
    "-c tcp_keepalives_count=3 -c tcp_user_timeout=30000"
)


def resilient_conninfo(conninfo: str, statement_timeout_ms: int) -> str:
    """Ajoute les reglages ci-dessus a conninfo (URL ou "cle=valeur"), sans ecraser l'existant."""
    if statement_timeout_ms <= 0:
        raise ValueError("statement_timeout_ms must be > 0")
    params = conninfo_to_dict(conninfo)
    for key, value in CLIENT_TCP.items():
        params.setdefault(key, value)
    ours = f"{SERVER_TCP} -c statement_timeout={statement_timeout_ms}"
    # Pour un meme -c, PostgreSQL garde le DERNIER : les options deja fournies passent apres les notres.
    params["options"] = f"{ours} {params['options']}" if params.get("options") else ours
    return make_conninfo(**params)
