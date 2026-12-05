from typing import Any

from marshmallow import EXCLUDE, Schema, fields, pre_load, validate


class BaseSchema(Schema):
    class Meta:
        unknown = EXCLUDE

    def _normalize(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return obj.strip()
        if isinstance(obj, list):
            return [self._normalize(x) for x in obj]
        if isinstance(obj, dict):
            return {k: self._normalize(v) for k, v in obj.items()}
        return obj

    @pre_load
    def normalize_input(self, data: Any, **kwargs: Any) -> Any:
        if data is None:
            return {}
        return self._normalize(data)


# Max lengths mirror EnderecoMixin's column sizes.
class EnderecoInputSchema(BaseSchema):
    logradouro = fields.String(required=True, validate=validate.Length(min=1, max=150))
    numero = fields.String(required=True, validate=validate.Length(min=1, max=20))
    bairro = fields.String(required=True, validate=validate.Length(min=1, max=100))
    cidade = fields.String(required=True, validate=validate.Length(min=1, max=100))
    cep = fields.String(required=True, validate=validate.Length(min=1, max=10))
    latitude = fields.Float(required=True)
    longitude = fields.Float(required=True)


class EnderecoResponseSchema(BaseSchema):
    logradouro = fields.String(dump_default=None)
    numero = fields.String(dump_default=None)
    bairro = fields.String(dump_default=None)
    cidade = fields.String(dump_default=None)
    cep = fields.String(dump_default=None)
    latitude = fields.Float(dump_default=None)
    longitude = fields.Float(dump_default=None)
