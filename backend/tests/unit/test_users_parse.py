"""Local user parser tests (fixture-driven, TESTING.md §8)."""

from app.devices.cisco_ios.users import parse_local_users

SAMPLE_CONFIG = """
version 17.15
!
hostname F10-SW-W-01
!
username alireza privilege 15 secret 9 $9$SomeLongSecretHashValue1234567890
username netauto privilege 15 algorithm-type scrypt secret 9 $9$AnotherHash987654
username monitor secret 5 $1$Md5StyleHash
username helpdesk
!
snmp-server community SomethingSecret RO
!
end
"""


def test_parse_local_users_normalized():
    users = {u.username: u for u in parse_local_users(SAMPLE_CONFIG)}
    assert set(users) == {"alireza", "netauto", "monitor", "helpdesk"}
    assert users["alireza"].privilege == 15
    assert users["alireza"].secret_type == "9"
    assert users["netauto"].secret_type == "9"
    assert users["monitor"].privilege == 1
    assert users["monitor"].secret_type == "5"
    assert users["helpdesk"].secret_type is None


def test_parser_never_returns_credential_material():
    for user in parse_local_users(SAMPLE_CONFIG):
        joined = f"{user.username} {user.privilege} {user.secret_type}"
        assert "$9$" not in joined
        assert "$1$" not in joined
        assert "Hash" not in joined


def test_duplicate_usernames_deduplicated():
    config = "username admin secret 5 x\nusername admin secret 9 y\n"
    users = parse_local_users(config)
    assert len(users) == 1
