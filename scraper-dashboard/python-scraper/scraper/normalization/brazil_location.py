"""Estado e cidade do Brasil a partir de textos livres ("CE", "ceara", "FORTALEZA - CE")."""
import re
import unicodedata

# UF -> (nome, região)
STATES = {
    "AC": ("Acre", "Norte"),
    "AL": ("Alagoas", "Nordeste"),
    "AP": ("Amapá", "Norte"),
    "AM": ("Amazonas", "Norte"),
    "BA": ("Bahia", "Nordeste"),
    "CE": ("Ceará", "Nordeste"),
    "DF": ("Distrito Federal", "Centro-Oeste"),
    "ES": ("Espírito Santo", "Sudeste"),
    "GO": ("Goiás", "Centro-Oeste"),
    "MA": ("Maranhão", "Nordeste"),
    "MT": ("Mato Grosso", "Centro-Oeste"),
    "MS": ("Mato Grosso do Sul", "Centro-Oeste"),
    "MG": ("Minas Gerais", "Sudeste"),
    "PA": ("Pará", "Norte"),
    "PB": ("Paraíba", "Nordeste"),
    "PR": ("Paraná", "Sul"),
    "PE": ("Pernambuco", "Nordeste"),
    "PI": ("Piauí", "Nordeste"),
    "RJ": ("Rio de Janeiro", "Sudeste"),
    "RN": ("Rio Grande do Norte", "Nordeste"),
    "RS": ("Rio Grande do Sul", "Sul"),
    "RO": ("Rondônia", "Norte"),
    "RR": ("Roraima", "Norte"),
    "SC": ("Santa Catarina", "Sul"),
    "SP": ("São Paulo", "Sudeste"),
    "SE": ("Sergipe", "Nordeste"),
    "TO": ("Tocantins", "Norte"),
}

# Cidades que dispensam o estado no texto: capitais e as maiores do Nordeste
KNOWN_CITIES = {
    "Rio Branco": "AC", "Maceió": "AL", "Macapá": "AP", "Manaus": "AM", "Salvador": "BA",
    "Fortaleza": "CE", "Brasília": "DF", "Vitória": "ES", "Goiânia": "GO", "São Luís": "MA",
    "Cuiabá": "MT", "Campo Grande": "MS", "Belo Horizonte": "MG", "Belém": "PA",
    "João Pessoa": "PB", "Curitiba": "PR", "Recife": "PE", "Teresina": "PI",
    "Rio de Janeiro": "RJ", "Natal": "RN", "Porto Alegre": "RS", "Porto Velho": "RO",
    "Boa Vista": "RR", "Florianópolis": "SC", "São Paulo": "SP", "Aracaju": "SE",
    "Palmas": "TO", "Campina Grande": "PB", "Caruaru": "PE", "Petrolina": "PE",
    "Feira de Santana": "BA", "Vitória da Conquista": "BA", "Mossoró": "RN", "Sobral": "CE",
    "Juazeiro do Norte": "CE", "Imperatriz": "MA", "Parnaíba": "PI", "Arapiraca": "AL",
    "Jaboatão dos Guararapes": "PE", "Olinda": "PE",
}

# Nomes que só existem como capital: corrigem um estado preenchido errado na fonte
_UNAMBIGUOUS_CITIES = {
    "Fortaleza", "Recife", "Salvador", "Maceió", "Teresina", "Aracaju", "João Pessoa", "São Luís",
}
_NOT_A_CITY = {"global", "brasil", "brazil", "remoto", "remote", "home office"}

_LOWERCASE_WORDS = {"de", "da", "do", "das", "dos", "e"}
_CITY_SUFFIX = re.compile(r"^(?P<city>.+?)\s*[/,-]\s*(?P<uf>[A-Za-z]{2})$")


def _key(text: str | None) -> str:
    decomposed = unicodedata.normalize("NFKD", (text or "").casefold())
    return " ".join(
        "".join(c for c in decomposed if not unicodedata.combining(c)).split()
    )


_STATE_KEYS = {_key(name): uf for uf, (name, _) in STATES.items()}
_CITY_KEYS = {_key(city): (city, uf) for city, uf in KNOWN_CITIES.items()}


def state_code(text: str | None) -> str | None:
    """"CE", "ce", "ceara" ou "Ceará" -> "CE". Texto que não é um estado -> None."""
    value = (text or "").strip()
    if value.upper() in STATES:
        return value.upper()
    return _STATE_KEYS.get(_key(value))


def known_city(text: str | None) -> tuple[str, str] | None:
    return _CITY_KEYS.get(_key(text))


def clean_city(text: str | None) -> str:
    """"FORTALEZA - CE" -> "Fortaleza"; grafia sem acento das cidades conhecidas é corrigida."""
    city = " ".join((text or "").split())
    match = _CITY_SUFFIX.match(city)
    if match and state_code(match["uf"]):
        city = match["city"].strip()
    known = known_city(city)
    if known:
        return known[0]
    if city.isupper() or city.islower():
        words = city.lower().split()
        city = " ".join(
            word if index and word in _LOWERCASE_WORDS else word.capitalize()
            for index, word in enumerate(words)
        )
    # "Lauro De Freitas" -> "Lauro de Freitas"
    return re.sub(r"(?<= )(De|Da|Do|Das|Dos|E)(?= )", lambda m: m[0].lower(), city)


def location_area(uf: str | None, city: str | None = None) -> list[str]:
    """Formato de `RawJob.location_area`: [país, região, estado, cidade]."""
    city = clean_city(city)
    if city in _UNAMBIGUOUS_CITIES:
        uf = KNOWN_CITIES[city]
    if uf not in STATES:
        return []
    name, region = STATES[uf]
    if _key(city) in _NOT_A_CITY:
        city = ""
    # "PERNAMBUCO - PE" no campo cidade é o estado repetido, não uma cidade
    if city and _key(city) in _STATE_KEYS and not known_city(city):
        city = ""
    return ["Brasil", region, name, city] if city else ["Brasil", region, name]


_PLACE_SEPARATOR = re.compile(r"\s*;\s*|\s+ou\s+", re.IGNORECASE)
_PART_SEPARATOR = re.compile(r"\s*[,/|]\s*|\s+-\s+")


def _place_area(place: str, in_brazil: bool) -> list[str]:
    parts = [part.strip() for part in _PART_SEPARATOR.split(place) if part.strip()]
    named = [part for part in parts if _key(part) not in {"brasil", "brazil"}]
    if not named:
        return []
    uf = state_code(named[-1])
    known = known_city(named[0])
    if len(named) == 1:
        return location_area(known[1], known[0]) if known else location_area(uf)
    # "Boston, MA" não é Maranhão: a sigla sozinha não prova que a vaga é no Brasil
    if uf and (in_brazil or len(named) < len(parts) or (known and known[1] == uf)):
        return location_area(uf, named[0])
    return []


def area_from_text(text: str | None, in_brazil: bool = False) -> list[str]:
    """"Joao Pessoa, Paraiba, Brasil" -> [país, região, estado, cidade].

    Com vários locais ("São Paulo, SP; Recife, PE"), o do Nordeste tem preferência.
    `in_brazil`: a empresa só publica endereços brasileiros, então "Patos, PB" basta.
    """
    areas = [_place_area(place, in_brazil) for place in _PLACE_SEPARATOR.split(text or "")]
    areas = [area for area in areas if area]
    return next((area for area in areas if area[1] == "Nordeste"), areas[0] if areas else [])
