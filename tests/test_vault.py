from app.vault import Vault


def test_a_value_round_trips():
    vault = Vault("a-secret")
    blob = vault.encrypt("tms_key_123")

    assert blob is not None
    assert "tms_key_123" not in blob
    assert vault.decrypt(blob) == "tms_key_123"


def test_the_ciphertext_differs_between_calls():
    # Fernet is randomised, so two conversations do not share a ciphertext
    vault = Vault("a-secret")
    assert vault.encrypt("tms_key_123") != vault.encrypt("tms_key_123")


def test_the_wrong_secret_cannot_read_it():
    blob = Vault("a-secret").encrypt("tms_key_123")

    assert Vault("another-secret").decrypt(blob) is None


def test_without_a_secret_nothing_is_stored():
    vault = Vault(None)

    assert vault.available is False
    assert vault.encrypt("tms_key_123") is None
    assert vault.decrypt("anything") is None


def test_an_empty_value_is_not_encrypted():
    assert Vault("a-secret").encrypt("") is None
    assert Vault("a-secret").decrypt("") is None
