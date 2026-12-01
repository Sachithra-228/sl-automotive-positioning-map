from mi.datasets.specs import extract_page, slug, filename_model_guess


def keys(text):
    return {(k, v) for k, v, *_ in extract_page(text)}


def test_numeric_specs_with_units_and_evidence():
    t = ("With a powerful 6 speed Transmission, 150 kW in both transmissions and a torque of 420 Nm (MT) & 500 Nm (AT). "
         "Equipped with 7 SRS Airbags and a 2.8 L turbo diesel engine. 998cc, Turbo 3 Cylinder. 36L Fuel Tank")
    k = keys(t)
    assert ("power_kw", "150") in k and ("torque_nm", "420") in k and ("torque_nm", "500") in k
    assert ("airbags", "7") in k and ("transmission_speeds", "6") in k
    assert ("engine_displacement_cc", "998") in k and ("engine_displacement_l", "2.8") in k
    assert ("fuel_tank_l", "36") in k
    row = next(r for r in extract_page(t) if r[0] == "power_kw")
    assert "150 kW" in row[4]            # snippet carries the evidence sentence


def test_no_invention_on_prose_and_context_guard():
    assert keys("The new Prius is stylish. Page 2.0 of 4. Call 011 2345678.") == set()
    assert ("engine_displacement_l", "2.0") not in keys("Boot space is 2.0 L bigger")    # needs engine context


def test_features_detected_once_per_page():
    t = "Adaptive Cruise Control keeps distance. Apple CarPlay and Android Auto. 12.3\" Full Digital cockpit. Panoramic Moonroof"
    k = {x for x, *_ in extract_page(t)}
    assert {"feature:adaptive_cruise_control", "feature:apple_carplay", "feature:android_auto", "feature:panoramic_roof"} <= k
    assert ("display_inch", "12.3") in keys(t)


def test_filename_fallback():
    assert filename_model_guess("https://x/y/fortuner-brochure.pdf", {"toyota-fortuner", "toyota-rush"}) == "toyota-fortuner"
    assert filename_model_guess("https://x/y/unknown.pdf", {"toyota-fortuner"}) is None
    assert slug("Land Cruiser 300") == "land-cruiser-300"
