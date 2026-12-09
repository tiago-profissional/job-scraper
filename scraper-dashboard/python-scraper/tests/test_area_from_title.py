import pytest

from scraper.normalization import area_from_title as module
from scraper.normalization.area_from_title import area_from_title
from scraper.sources.adzuna import AREAS


@pytest.mark.parametrize(
    ("title", "area"),
    [
        ("Técnico de Enfermagem", "Saúde"),
        ("Enfermeiras Em Paço Do Lumiar", "Saúde"),
        ("Professor de geometria - - Natal", "Educação"),
        ("Desenvolvedor Javascript", "Tecnologia"),
        ("CONSULTOR(A) DE VENDAS EXTERNO – MESSEJANA – CE", "Vendas"),
        ("Operador de Telemarketing Ativo - CE", "Atendimento"),
        ("Operador(a) de Caixa ATACADÃO - CE", "Varejo"),
        ("Auxiliar de Cozinha", "Hotelaria"),
        ("AUXILIAR DE SERVIÇOS GERAIS", "Limpeza"),
        ("Operador De Empilhadeira", "Logística"),
        ("Mecânico de Refrigeração", "Manutenção"),
        ("Pedreiro Em Cruz", "Construção"),
        ("Auxiliar de Produção", "Indústria"),
        ("Técnico em Segurança do Trabalho", "Engenharia"),
        ("Assistente Contábil", "Finanças"),
        ("Auxiliar Administrativo", "Administrativo"),
        ("Analista de Departamento Pessoal", "RH"),
        ("Assistente de Marketing", "Marketing"),
        ("Designer Gráfico", "Design"),
        ("Advogado Cível", "Jurídico"),
        ("Corretor de Imóveis", "Imobiliário"),
        ("Procuro babá em Recife", "Social"),
        ("Inspetor de Qualidade", "Qualidade"),
        ("Montador Fotovoltaico Ii", "Energia"),
        ("Agente de Viagens", "Turismo"),
        ("Analista de Consultoria", "Consultoria"),
    ],
)
def test_area_from_common_titles(title, area):
    assert area_from_title(title) == area


@pytest.mark.parametrize(
    ("title", "area"),
    [
        # o primeiro termo do título vale mais
        ("Vendedor de Material de Construção", "Vendas"),
        ("Auxiliar Administrativo Obra - CE", "Administrativo"),
        ("Propagandista Médico", "Vendas"),
        ("Desenvolvedor(a) de Mercado", "Vendas"),
        # genérico só decide quando não há nada específico
        ("Atendente de Restaurante", "Hotelaria"),
        ("Recepcionista - Hotel Arco Íris", "Atendimento"),
        ("Recepcionista de Consultório", "Atendimento"),
        ("Assistente de Consultório (Oftalmologia)", "Saúde"),
        # laboratório pode ser clínico, químico ou de mineração
        ("Auxiliar de Laboratório", "Outros"),
        ("Analista de Laboratório Químico", "Qualidade"),
        ("Aeroporto | Analista Manutenção Pleno", "Manutenção"),
        # "diarista" no meio do título é turno, não faxina
        ("Diarista Em Penedo", "Limpeza"),
        ("Transfusionista Diarista", "Saúde"),
    ],
)
def test_ambiguous_titles(title, area):
    assert area_from_title(title) == area


@pytest.mark.parametrize(
    "title",
    ["Jovem Aprendiz - Administrativo", "Estágio em Marketing", "Estagiária de Psicologia",
     "Propagandista Trainee", "Vagas de Estágios"],
)
def test_internships_have_their_own_area(title):
    assert area_from_title(title) == "Estágio"


def test_parentheses_and_brackets_only_count_when_the_rest_says_nothing():
    assert area_from_title("[Distribuição] Auxiliar Administrativo") == "Administrativo"
    assert area_from_title("Atendente (Segmento De Hotelaria)") == "Atendimento"
    assert area_from_title("Gerente de Setor (Depósito)") == "Logística"


@pytest.mark.parametrize(
    "title",
    ["Assistente de Operações", "Supervisor - Natal", "Vigilante - BA", "Porteiro Hospital",
     "Manicure Em Caucaia", "Cuidador De Cachorros", "", None],
)
def test_unknown_when_the_title_does_not_tell(title):
    assert area_from_title(title) == "Outros"


def test_only_uses_the_areas_the_portal_already_receives():
    known = set(AREAS.values())
    used = set(module._SPECIFIC) | set(module._GENERIC) | {"Estágio"}

    assert used - {"Outros"} == known
