from freefall.providers.win_trust import sddl_trusted

ME = "S-1-5-21-1-2-3-1001"


def test_owner_and_writers():
    base = f"O:{ME}D:PAI(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;{ME})"
    assert sddl_trusted(base, ME)
    assert sddl_trusted(base + "(A;;0x1200a9;;;BU)", ME)  # read and execute
    assert sddl_trusted(base + "(A;OICIIO;GA;;;WD)", ME)  # inherit only
    for extra in ("(A;;FA;;;BU)", "(A;;0x1301bf;;;AU)", "(A;;DC;;;WD)", "(A;;??;;;BU)", "(XA;;FA;;;WD;(x))"):
        assert not sddl_trusted(base + extra, ME), extra
    assert not sddl_trusted("O:S-1-5-21-9D:(A;;FA;;;SY)", ME)  # someone else's file
    assert not sddl_trusted(f"O:{ME}D:NO_ACCESS_CONTROL", ME)
    assert not sddl_trusted("garbage", ME)
