"""Registro de drivers. Um driver = um módulo com META e generate(cfg) -> str.

Regra do projeto: um vendor só entra aqui com fontes OFICIAIS declaradas em META["sources"]
(URL do fabricante + data da conferência) e só gera o que foi conferido nelas. O que não foi
verificado não é gerado por palpite. Para um novo vendor: criar o módulo e acrescentá-lo abaixo.
"""
from . import cisco, edgeos, fortinet, huawei, mikrotik, paloalto, sophos, vyos

DRIVERS = {m.META["id"]: m for m in (mikrotik, vyos, cisco, fortinet, paloalto, sophos, edgeos, huawei)}
