"""The identity module (EPIC-01): accounts, sessions, profile, password reset, email verification.

Card B0 declares the endpoints as stubs; the behaviour cards B1 to B12 fill them in. B0 registers
no error code: each behaviour card registers a code (`registry.add_error_codes`) when it first
returns it, after the texts of the code exist in `tripmate-contracts` (card C0).
"""
