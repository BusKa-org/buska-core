import pytest
from marshmallow import ValidationError, fields

from buska_core.schemas import BaseSchema, EnderecoInputSchema, EnderecoResponseSchema

ENDERECO = {
    "logradouro": " Rua A ",
    "numero": "10",
    "bairro": "Centro",
    "cidade": "João Pessoa",
    "cep": "58000-000",
    "latitude": -7.1,
    "longitude": -34.8,
}


def test_base_schema_excludes_unknown_and_strips_recursively():
    class S(BaseSchema):
        nome = fields.String()
        tags = fields.List(fields.Dict())

    assert S().load({"nome": "  x ", "tags": [{"a": " b "}], "extra": 1}) == {
        "nome": "x",
        "tags": [{"a": "b"}],
    }


def test_base_schema_never_strips_passwords():
    class S(BaseSchema):
        senha = fields.String()
        nova_senha = fields.String()
        current_password = fields.String(data_key="currentPassword")
        pin = fields.String(metadata={"strip": False})
        password_hint = fields.String(metadata={"strip": True})
        nested = fields.Dict()
        nome = fields.String()

    raw = {
        "senha": " a b ",
        "nova_senha": " c ",
        "currentPassword": " d ",
        "pin": " 1 ",
        "password_hint": " h ",
        "nested": {"password": " e ", "x": " y "},
        "nome": " n ",
    }
    assert S().load(raw) == {
        "senha": " a b ",
        "nova_senha": " c ",
        "current_password": " d ",
        "pin": " 1 ",
        "password_hint": "h",
        "nested": {"password": " e ", "x": "y"},
        "nome": "n",
    }


def test_nested_base_schema_applies_its_own_strip_markers():
    class Inner(BaseSchema):
        pin = fields.String(metadata={"strip": False})
        nome = fields.String()

    class Outer(BaseSchema):
        inner = fields.Nested(Inner)

    assert Outer().load({"inner": {"pin": " 1 ", "nome": " n "}}) == {
        "inner": {"pin": " 1 ", "nome": "n"}
    }


def test_base_schema_treats_none_as_empty_payload():
    assert BaseSchema().load(None) == {}


def test_endereco_input_strips_and_loads():
    assert EnderecoInputSchema().load({**ENDERECO, "x": 1})["logradouro"] == "Rua A"


@pytest.mark.parametrize(
    "field,size",
    [("logradouro", 150), ("numero", 20), ("bairro", 100), ("cidade", 100), ("cep", 10)],
)
def test_endereco_input_enforces_column_sizes(field, size):
    EnderecoInputSchema().load({**ENDERECO, field: "a" * size})
    with pytest.raises(ValidationError) as exc:
        EnderecoInputSchema().load({**ENDERECO, field: "a" * (size + 1)})
    assert field in exc.value.messages


def test_endereco_input_rejects_blank_after_strip():
    with pytest.raises(ValidationError):
        EnderecoInputSchema().load({**ENDERECO, "numero": "   "})


def test_endereco_response_dumps_missing_as_none():
    assert EnderecoResponseSchema().dump({"cidade": "X"})["logradouro"] is None


@pytest.mark.parametrize("field,value", [("latitude", 90.1), ("longitude", -180.1)])
def test_endereco_input_rejects_out_of_range_coordinates(field, value):
    with pytest.raises(ValidationError) as exc:
        EnderecoInputSchema().load({**ENDERECO, field: value})
    assert field in exc.value.messages


def test_endereco_input_loads_optional_estado_and_complemento():
    data = EnderecoInputSchema().load({**ENDERECO, "estado": "PB", "complemento": "Apto 1"})
    assert (data["estado"], data["complemento"]) == ("PB", "Apto 1")
