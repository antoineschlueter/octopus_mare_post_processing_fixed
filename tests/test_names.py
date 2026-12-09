from octopus_fixed.names import UNITS, RELEASED, new_name, lab_id


def test_mapping_is_one_to_one():
    published = [v[0] for v in UNITS.values()]
    assert len(set(published)) == len(published) == 8
    for lab in UNITS:
        assert lab_id(new_name(lab)) == lab


def test_released_units_follow_routes_2_to_4():
    assert sorted(new_name(s) for s in RELEASED) == ["I_2", "I_3", "I_4", "O_2", "O_3", "O_4"]
    for s in RELEASED:
        assert UNITS[s][2] == int(new_name(s)[-1])      # unit k stands next to route k
