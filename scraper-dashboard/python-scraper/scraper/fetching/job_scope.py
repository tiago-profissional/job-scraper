import re
import unicodedata

MAX_JOB_AGE_DAYS = 45

NORTHEAST_STATES = (
    "Alagoas",
    "Bahia",
    "Ceará",
    "Maranhão",
    "Paraíba",
    "Pernambuco",
    "Piauí",
    "Rio Grande do Norte",
    "Sergipe",
)

# Fontes lidas só pela API ou pelo RSS: a página da vaga nunca é aberta (os termos
# da Jobicy e da Himalayas vetam robôs no site). A vaga sai do ar quando a coleta
# deixa de reencontrá-la por este número de dias: 3 quando a fonte devolve a lista
# completa, 7 quando devolve só as mais recentes.
FEED_SOURCE_MAX_STALE_DAYS = {
    "jobicy": 3,
    "quickin": 3,
    "himalayas": 7,
    "remoteok": 7,
    "weworkremotely": 7,
}
# O Quickin reúne várias empresas e o prazo dele conta por empresa. Uma empresa que
# não traz vaga nenhuma por este número de dias (erro contínuo, página fechada ou
# todas as vagas encerradas) deixa de segurar as vagas antigas dela.
SILENT_COMPANY_MAX_DAYS = 10

TARGET_TERMS = (
    "brazil",
    "brasil",
    "remote",
    "remoto",
    "latam",
    "latin america",
    "américa latina",
    "anywhere",
    "worldwide",
    "americas",
    "Maranhão",
    "MA",
    "Piauí",
    "PI",
    "Ceará",
    "CE",
    "Rio Grande do Norte",
    "RN",
    "Paraíba",
    "PB",
    "Pernambuco",
    "PE",
    "Alagoas",
    "AL",
    "Sergipe",
    "SE",
    "Bahia",
    "BA",
    "São Luís",
    "Teresina",
    "Fortaleza",
    "Natal",
    "João Pessoa",
    "Recife",
    "Maceió",
    "Aracaju",
    "Salvador",
    "Campina Grande",
    "Caruaru",
    "Petrolina",
    "Juazeiro",
    "Feira de Santana",
    "Vitória da Conquista",
    "Imperatriz",
    "Mossoró",
    "Sobral",
    "Juazeiro do Norte",
    "Barreiras",
    "Ilhéus",
    "Itabuna",
    "Parnaíba",
    "Crato",
    "Garanhuns",
    "São Paulo",
    "Rio de Janeiro",
    "Belo Horizonte",
    "Curitiba",
    "Porto Alegre",
    "Florianópolis",
    "Brasília",
)


def _normalize_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _flatten_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(_flatten_text(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(_flatten_text(item) for item in value)
    return ""


_TARGET_PATTERN = re.compile(
    r"(?<!\w)(?:"
    + "|".join(
        re.escape(_normalize_text(term))
        for term in sorted(TARGET_TERMS, key=len, reverse=True)
    )
    + r")(?!\w)"
)


_OPEN_TO_BRAZIL = re.compile(
    r"\b(brazil|brasil|latam|latin america|america latina|south america|americas|"
    r"worldwide|global|all locations|anywhere in the world)\b|^anywhere$"
)


def accepts_brazil(location: str | None) -> bool:
    """O campo de local de uma vaga remota aceita quem mora no Brasil?

    Mais estrito que matches_target_scope: "Anywhere in the US" e local vazio não valem.
    """
    return bool(_OPEN_TO_BRAZIL.search(_normalize_text(location or "").strip()))


def matches_target_scope(*values: object) -> bool:
    text = _normalize_text(" ".join(_flatten_text(value) for value in values))
    return bool(_TARGET_PATTERN.search(text))
