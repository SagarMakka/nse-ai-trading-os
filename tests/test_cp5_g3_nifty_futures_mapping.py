from datetime import date
from pathlib import Path

import pytest

from nse_v2.cp5_g3_nifty_futures_mapping import (
    FuturesContract,
    FuturesMappingError,
    reject_sealed_path,
    select_near_next,
    validate_contracts,
    validate_expected_expiries,
)


def contract(token, security_id, expiry, available_from="2021-10-01", available_to=None):
    return FuturesContract(
        nse_token=token,
        dhan_security_id=security_id,
        symbol="NIFTY",
        instrument="FUTIDX",
        expiry_date=date.fromisoformat(expiry),
        available_from=date.fromisoformat(available_from),
        available_to=date.fromisoformat(available_to) if available_to else None,
    )


def test_near_and_next_are_chronological_and_expiry_day_is_included():
    contracts = [
        contract("t1", "d1", "2021-10-28"),
        contract("t2", "d2", "2021-11-25"),
        contract("t3", "d3", "2021-12-30"),
    ]
    near, nxt = select_near_next(contracts, date(2021, 10, 28), development_max_date=date(2026, 7, 9))
    assert (near.expiry_date, nxt.expiry_date) == (date(2021, 10, 28), date(2021, 11, 25))
    near, nxt = select_near_next(contracts, date(2021, 10, 29), development_max_date=date(2026, 7, 9))
    assert (near.expiry_date, nxt.expiry_date) == (date(2021, 11, 25), date(2021, 12, 30))


def test_availability_window_prevents_future_contract_leakage():
    contracts = [
        contract("t1", "d1", "2021-10-28"),
        contract("t2", "d2", "2021-11-25", available_from="2021-10-29"),
        contract("t3", "d3", "2021-12-30"),
    ]
    near, nxt = select_near_next(contracts, date(2021, 10, 28), development_max_date=date(2026, 7, 9))
    assert (near.nse_token, nxt.nse_token) == ("t1", "t3")


def test_validation_fails_closed_for_duplicates_and_missing_expiries():
    base = [contract("t1", "d1", "2021-10-28"), contract("t2", "d2", "2021-11-25")]
    with pytest.raises(FuturesMappingError, match="DUPLICATE_CONTRACT_IDENTITY"):
        validate_contracts(base + [contract("t3", "d3", "2021-10-28")])
    missing, ambiguous = validate_expected_expiries(
        [date(2021, 10, 28), date(2021, 11, 25), date(2021, 12, 30)], base
    )
    assert missing == (date(2021, 12, 30),)
    assert ambiguous == ()


def test_post_cutoff_and_sealed_path_are_rejected():
    contracts = [contract("t1", "d1", "2021-10-28"), contract("t2", "d2", "2021-11-25")]
    with pytest.raises(FuturesMappingError, match="POST_CUTOFF_DATE"):
        select_near_next(contracts, date(2026, 7, 10), development_max_date=date(2026, 7, 9))
    with pytest.raises(FuturesMappingError, match="SEALED_PATH_FORBIDDEN"):
        reject_sealed_path(Path("C:/NSE2-CP5/sealed/holdout_v1/raw/x"), Path("C:/NSE2-CP5/sealed/holdout_v1"))

