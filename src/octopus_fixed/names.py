"""Sensor nomenclature.

The code works with the LAB ids (the folder names on the SD-card copies, I_1 … O_4).
The published names follow the walking routes of the mobile campaign: a sensor is named after
the route k that passes its house (I_k indoor, O_k outdoor). Applied only at release time.
"""

# lab id -> (published name, house, route)
UNITS = {
    "I_1": ("I_2", "A", 2), "O_4": ("O_2", "A", 2),   # Casa das Mulheres
    "I_4": ("I_3", "B", 3), "O_3": ("O_3", "B", 3),   # Areninha
    "I_3": ("I_4", "C", 4), "O_2": ("O_4", "C", 4),   # Capanema
    "I_2": ("I_1", "D", 1), "O_1": ("O_1", "D", 1),   # Praia de Ramos (not released, see README)
}
HOUSE_NAME = {"A": "Casa das Mulheres", "B": "Areninha", "C": "Capanema", "D": "Praia de Ramos"}
RELEASED = ["I_1", "O_4", "I_4", "O_3", "I_3", "O_2"]    # lab ids, in the order of the published names I_2, O_2, I_3 …


def new_name(lab: str) -> str:
    return UNITS[lab][0]


def lab_id(new: str) -> str:
    return {v[0]: k for k, v in UNITS.items()}[new]
