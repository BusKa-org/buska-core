from typing import Any

from marshmallow import EXCLUDE, Schema, fields, pre_load, validate


def _is_password_key(key: Any) -> bool:
    return isinstance(key, str) and ("senha" in key.lower() or "password" in key.lower())


class BaseSchema(Schema):
    """Strips strings recursively on load, except passwords: keys containing
    "senha"/"password", unless the field sets ``metadata={"strip": True}``, and
    any field with ``metadata={"strip": False}``."""

    class Meta:
        unknown = EXCLUDE

    def _normalize(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return obj.strip()
        if isinstance(obj, list):
            return [self._normalize(x) for x in obj]
        if isinstance(obj, dict):
            return {k: v if _is_password_key(k) else self._normalize(v) for k, v in obj.items()}
        return obj

    def _strips(self, key: str, field: fields.Field | None) -> bool:
        if isinstance(field, fields.Nested) and isinstance(field.schema, BaseSchema):
            return False  # the nested schema's own pre_load applies its own markers
        if field is not None and "strip" in field.metadata:
            return bool(field.metadata["strip"])
        return not (_is_password_key(key) or (field is not None and _is_password_key(field.name)))

    @pre_load
    def normalize_input(self, data: Any, **kwargs: Any) -> Any:
        if data is None:
            return {}
        if not isinstance(data, dict):
            return self._normalize(data)
        by_key = {f.data_key or name: f for name, f in self.load_fields.items()}
        return {
            k: self._normalize(v) if self._strips(k, by_key.get(k)) else v for k, v in data.items()
        }


# Max lengths mirror EnderecoMixin's column sizes.
class EnderecoInputSchema(BaseSchema):
    logradouro = fields.String(required=True, validate=validate.Length(min=1, max=150))
    numero = fields.String(required=True, validate=validate.Length(min=1, max=20))
    bairro = fields.String(required=True, validate=validate.Length(min=1, max=100))
    cidade = fields.String(required=True, validate=validate.Length(min=1, max=100))
    cep = fields.String(required=True, validate=validate.Length(min=1, max=10))
    estado = fields.String(validate=validate.Length(max=2))
    complemento = fields.String(validate=validate.Length(max=100))
    latitude = fields.Float(required=True, validate=validate.Range(min=-90, max=90))
    longitude = fields.Float(required=True, validate=validate.Range(min=-180, max=180))


class EnderecoResponseSchema(BaseSchema):
    logradouro = fields.String(dump_default=None)
    numero = fields.String(dump_default=None)
    bairro = fields.String(dump_default=None)
    cidade = fields.String(dump_default=None)
    cep = fields.String(dump_default=None)
    estado = fields.String(dump_default=None)
    complemento = fields.String(dump_default=None)
    latitude = fields.Float(dump_default=None)
    longitude = fields.Float(dump_default=None)
