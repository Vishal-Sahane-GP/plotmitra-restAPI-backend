from datetime import datetime
from decimal import Decimal

from rest_framework.renderers import JSONRenderer
from rest_framework.utils.encoders import JSONEncoder


class ApiJSONEncoder(JSONEncoder):
    """Values as FastAPI sent them"""

    def default(self, obj):
        if isinstance(obj, datetime):
            return obj.isoformat()  # …+00:00; DRF would change the ending to Z
        if isinstance(obj, Decimal):  # numeric columns: a number; DRF would send text
            return int(obj) if obj.as_tuple().exponent >= 0 else float(obj)
        return super().default(obj)


class ApiJSONRenderer(JSONRenderer):
    encoder_class = ApiJSONEncoder
