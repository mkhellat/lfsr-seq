from lfsr.versioning import compute_identity_key


class TestComputeIdentityKey:
    def test_same_lfsr_same_key(self):
        key_a = compute_identity_key([1, 1, 0], 2)
        key_b = compute_identity_key([1, 1, 0], 2)
        assert key_a == key_b

    def test_different_coefficients_different_key(self):
        key_a = compute_identity_key([1, 1, 0], 2)
        key_b = compute_identity_key([1, 0, 1], 2)
        assert key_a["hash"] != key_b["hash"]

    def test_different_field_order_different_key(self):
        key_a = compute_identity_key([1, 1, 0], 2)
        key_b = compute_identity_key([1, 1, 0], 3)
        assert key_a["hash"] != key_b["hash"]

    def test_label_contains_field_order_and_degree(self):
        key = compute_identity_key([1, 1, 0], 2)
        assert "gf2" in key["label"]
        assert "deg3" in key["label"]

    def test_hash_is_short_hex(self):
        key = compute_identity_key([1, 1, 0], 2)
        assert len(key["hash"]) == 8
        int(key["hash"], 16)  # raises ValueError if not valid hex
