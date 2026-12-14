# -*- coding: utf-8 -*-
"""
REBORN-OBF-V1 AES-128-CTR stream decryption.

Matches nebula/manager/internal/obf/obf.go (`NewStreamAt`):
- 16-byte AES-128 key from 32-char hex `key_hex`.
- 16-byte initial 128-bit big-endian counter from 32-char hex `nonce_hex`.
- At `byte_offset >= 0`:
    block_index = byte_offset // 16
    in_block = byte_offset % 16
    counter_int = (int.from_bytes(nonce, 'big') + block_index) & ((1 << 128) - 1)
    iv_bytes = counter_int.to_bytes(16, 'big')
  Then discard `in_block` keystream bytes before decrypting user data.
"""

import ctypes
import ctypes.util
import threading

_MASK_128 = (1 << 128) - 1
_AES_BLOCK_SIZE = 16

_SELECTED_BACKEND = None
_BACKEND_LOCK = threading.Lock()


def is_valid_obf_keys(key_hex, nonce_hex):
    """Return True if both key_hex and nonce_hex decode to 16 bytes (32 hex chars)."""
    try:
        k = bytes.fromhex((key_hex or "").strip())
        n = bytes.fromhex((nonce_hex or "").strip())
        return len(k) == 16 and len(n) == 16
    except ValueError:
        return False


def _parse_key_nonce_offset(key_hex, nonce_hex, byte_offset):
    if byte_offset < 0:
        raise ValueError("byte_offset must be >= 0")
    try:
        key = bytes.fromhex((key_hex or "").strip())
    except ValueError as exc:
        raise ValueError("key_hex invalida (se requieren 32 hex / 16 bytes)") from exc
    if len(key) != 16:
        raise ValueError("key_hex invalida (se requieren 32 hex / 16 bytes)")

    try:
        nonce = bytes.fromhex((nonce_hex or "").strip())
    except ValueError as exc:
        raise ValueError("nonce_hex invalida (se requieren 32 hex / 16 bytes)") from exc
    if len(nonce) != 16:
        raise ValueError("nonce_hex invalida (se requieren 32 hex / 16 bytes)")

    block_index = int(byte_offset) // _AES_BLOCK_SIZE
    in_block = int(byte_offset) % _AES_BLOCK_SIZE
    counter_int = (int.from_bytes(nonce, "big") + block_index) & _MASK_128
    iv_bytes = counter_int.to_bytes(16, "big")
    return key, iv_bytes, counter_int, in_block


class _BaseCTRStream:
    def decrypt(self, data):
        raise NotImplementedError

    def close(self):
        pass


# -------------------- 1. PyCryptodome(x) --------------------

def _make_pycryptodome_stream(aes_mod, counter_mod, key, iv_bytes, counter_int, in_block):
    try:
        cipher = aes_mod.new(key, aes_mod.MODE_CTR, nonce=b"", initial_value=iv_bytes)
    except TypeError:
        if counter_mod is None:
            raise
        ctr = counter_mod.new(128, initial_value=counter_int)
        cipher = aes_mod.new(key, aes_mod.MODE_CTR, counter=ctr)
    if in_block > 0:
        cipher.decrypt(b"\x00" * in_block)
    return cipher


class _PyCryptodomeStream(_BaseCTRStream):
    def __init__(self, cipher):
        self._cipher = cipher

    def decrypt(self, data):
        if not data:
            return b""
        return self._cipher.decrypt(data)


def _create_pycryptodomex(key, iv_bytes, counter_int, in_block):
    from Cryptodome.Cipher import AES
    try:
        from Cryptodome.Util import Counter
    except ImportError:
        Counter = None
    return _PyCryptodomeStream(
        _make_pycryptodome_stream(AES, Counter, key, iv_bytes, counter_int, in_block)
    )


def _create_pycryptodome(key, iv_bytes, counter_int, in_block):
    from Crypto.Cipher import AES
    try:
        from Crypto.Util import Counter
    except ImportError:
        Counter = None
    return _PyCryptodomeStream(
        _make_pycryptodome_stream(AES, Counter, key, iv_bytes, counter_int, in_block)
    )


# -------------------- 2. cryptography --------------------

class _CryptographyStream(_BaseCTRStream):
    def __init__(self, decryptor):
        self._dec = decryptor

    def decrypt(self, data):
        if not data:
            return b""
        return self._dec.update(data)

    def close(self):
        if self._dec is not None:
            try:
                self._dec.finalize()
            except Exception:
                pass
            self._dec = None


def _create_cryptography(key, iv_bytes, counter_int, in_block):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    dec = Cipher(algorithms.AES(key), modes.CTR(iv_bytes)).decryptor()
    if in_block > 0:
        dec.update(b"\x00" * in_block)
    return _CryptographyStream(dec)


# -------------------- 3. OpenSSL libcrypto (ctypes) --------------------

_OPENSSL_LOCK = threading.Lock()
_OPENSSL_API = None
_OPENSSL_FAILED = False


def _load_openssl_api():
    global _OPENSSL_API, _OPENSSL_FAILED
    if _OPENSSL_API is not None:
        return _OPENSSL_API
    if _OPENSSL_FAILED:
        return None
    with _OPENSSL_LOCK:
        if _OPENSSL_API is not None:
            return _OPENSSL_API
        if _OPENSSL_FAILED:
            return None

        candidates = [None]
        found = ctypes.util.find_library("crypto")
        if found:
            candidates.append(found)
        candidates.extend([
            "libcrypto.so.3",
            "libcrypto.so.1.1",
            "libcrypto.so",
            "libcrypto.dylib",
            "libcrypto-3-x64.dll",
            "libcrypto-1_1-x64.dll",
            "libcrypto-3.dll",
            "libcrypto-1_1.dll",
        ])

        for name in candidates:
            try:
                lib = ctypes.CDLL(name)
                evp_new = lib.EVP_CIPHER_CTX_new
                evp_free = lib.EVP_CIPHER_CTX_free
                evp_aes_128_ctr = lib.EVP_aes_128_ctr
                evp_init = lib.EVP_DecryptInit_ex
                evp_update = lib.EVP_DecryptUpdate
                evp_pad = lib.EVP_CIPHER_CTX_set_padding
            except Exception:
                continue

            evp_new.argtypes = []
            evp_new.restype = ctypes.c_void_p

            evp_free.argtypes = [ctypes.c_void_p]
            evp_free.restype = None

            evp_aes_128_ctr.argtypes = []
            evp_aes_128_ctr.restype = ctypes.c_void_p

            evp_init.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
            ]
            evp_init.restype = ctypes.c_int

            evp_update.argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
                ctypes.c_char_p,
                ctypes.c_int,
            ]
            evp_update.restype = ctypes.c_int

            evp_pad.argtypes = [ctypes.c_void_p, ctypes.c_int]
            evp_pad.restype = ctypes.c_int

            _OPENSSL_API = (evp_new, evp_free, evp_aes_128_ctr, evp_init, evp_update, evp_pad)
            return _OPENSSL_API

        _OPENSSL_FAILED = True
        return None


class _OpenSSLCTRStream(_BaseCTRStream):
    def __init__(self, api, key, iv_bytes, in_block):
        self._evp_free = api[1]
        self._evp_update = api[4]
        self._ctx = api[0]()
        if not self._ctx:
            raise RuntimeError("EVP_CIPHER_CTX_new failed")
        try:
            cipher_ptr = api[2]()
            if not cipher_ptr:
                raise RuntimeError("EVP_aes_128_ctr failed")
            if api[3](self._ctx, cipher_ptr, None, key, iv_bytes) != 1:
                raise RuntimeError("EVP_DecryptInit_ex failed")
            api[5](self._ctx, 0)
            if in_block > 0:
                self.decrypt(b"\x00" * in_block)
        except Exception:
            self.close()
            raise

    def decrypt(self, data):
        if not data:
            return b""
        if not self._ctx:
            raise RuntimeError("CTR stream is closed")
        n = len(data)
        out_buf = ctypes.create_string_buffer(n + _AES_BLOCK_SIZE)
        out_len = ctypes.c_int(0)
        if self._evp_update(self._ctx, out_buf, ctypes.byref(out_len), data, n) != 1:
            raise RuntimeError("EVP_DecryptUpdate failed")
        return out_buf.raw[: out_len.value]

    def close(self):
        ctx = getattr(self, "_ctx", None)
        if ctx:
            self._ctx = None
            try:
                self._evp_free(ctx)
            except Exception:
                pass

    def __del__(self):
        self.close()


def _create_openssl(key, iv_bytes, counter_int, in_block):
    api = _load_openssl_api()
    if api is None:
        raise ImportError("OpenSSL libcrypto not available")
    return _OpenSSLCTRStream(api, key, iv_bytes, in_block)


# -------------------- 4. pyaes (pure Python fallback) --------------------

class _PyaesStream(_BaseCTRStream):
    def __init__(self, cipher):
        self._cipher = cipher

    def decrypt(self, data):
        if not data:
            return b""
        return self._cipher.decrypt(data)


def _create_pyaes(key, iv_bytes, counter_int, in_block):
    import pyaes
    ctr = pyaes.Counter(initial_value=counter_int)
    cipher = pyaes.AESModeOfOperationCTR(key, counter=ctr)
    if in_block > 0:
        cipher.decrypt(b"\x00" * in_block)
    return _PyaesStream(cipher)


_BACKENDS = (
    ("pycryptodomex", _create_pycryptodomex),
    ("pycryptodome", _create_pycryptodome),
    ("cryptography", _create_cryptography),
    ("openssl_ctypes", _create_openssl),
    ("pyaes", _create_pyaes),
)

_BACKEND_MAP = dict(_BACKENDS)


def _self_test_backend(factory):
    """
    Verify backend against NIST SP 800-38A F.5.1 AES-128-CTR test vector,
    non-block-aligned offset seeking, multi-chunk statefulness, and 64-bit carry wrap.
    """
    # NIST SP 800-38A F.5.1 AES-128-CTR
    nist_key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
    nist_iv = bytes.fromhex("f0f1f2f3f4f5f6f7f8f9fafbfcfdfeff")
    nist_pt = bytes.fromhex(
        "6bc1bee22e409f96e93d7e117393172a"
        "ae2d8a571e03ac9c9eb76fac45af8e51"
        "30c81c46a35ce411e5fbc1191a0a52ef"
        "f69f2445df4f9b17ad2b417be66c3710"
    )
    nist_ct = bytes.fromhex(
        "874d6191b620e3261bef6864990db6ce"
        "9806f66b7970fdff8617187bb9fffdff"
        "5ae4df3edbd5d35e5b4f09020db03eab"
        "1e031dda2fbe03d1792170a0f3009cee"
    )
    s = factory(nist_key, nist_iv, int.from_bytes(nist_iv, "big"), 0)
    try:
        dec = s.decrypt(nist_ct)
        if dec != nist_pt:
            return False
    finally:
        s.close()

    # Non-aligned offset 37 + multi-chunk + 64-bit carry wrap
    carry_key_hex = "00112233445566778899aabbccddeeff"
    carry_nonce_hex = "0000000000000000ffffffffffffffff"
    plain = b"REBORN-OBF-V1-CARRY-TEST-0123456789-" * 4
    k, iv0, c0, ib0 = _parse_key_nonce_offset(carry_key_hex, carry_nonce_hex, 0)
    enc = factory(k, iv0, c0, ib0)
    try:
        ct = enc.decrypt(plain)
    finally:
        enc.close()

    # Decrypt from offset 16 (requires 64-bit hi increment) and offset 37 (non-aligned)
    for off in (16, 37):
        k2, iv2, c2, ib2 = _parse_key_nonce_offset(carry_key_hex, carry_nonce_hex, off)
        dec_s = factory(k2, iv2, c2, ib2)
        try:
            # Split into awkward chunks (7, 19, rest)
            part1 = dec_s.decrypt(ct[off : off + 7])
            part2 = dec_s.decrypt(ct[off + 7 : off + 26])
            part3 = dec_s.decrypt(ct[off + 26 :])
            if part1 + part2 + part3 != plain[off:]:
                return False
        finally:
            dec_s.close()

    return True


def _select_backend():
    global _SELECTED_BACKEND
    if _SELECTED_BACKEND is not None:
        return _SELECTED_BACKEND
    with _BACKEND_LOCK:
        if _SELECTED_BACKEND is not None:
            return _SELECTED_BACKEND
        for name, factory in _BACKENDS:
            try:
                if _self_test_backend(factory):
                    _SELECTED_BACKEND = name
                    return _SELECTED_BACKEND
            except Exception:
                continue
        raise RuntimeError("No working AES-128-CTR backend found (install pyaes or pycryptodome)")


def available_backends():
    """Return list of backend names that pass the self-test in current environment."""
    ok = []
    for name, factory in _BACKENDS:
        try:
            if _self_test_backend(factory):
                ok.append(name)
        except Exception:
            pass
    return ok


def get_backend_name():
    """Return the active AES-128-CTR backend name."""
    return _select_backend()


def create_ctr_stream(key_hex, nonce_hex, byte_offset=0, backend=None):
    """Create a stateful AES-128-CTR decryptor positioned at `byte_offset`."""
    name = backend or _select_backend()
    factory = _BACKEND_MAP.get(name)
    if factory is None:
        raise ValueError(f"Unknown AES backend: {name}")
    key, iv_bytes, counter_int, in_block = _parse_key_nonce_offset(key_hex, nonce_hex, byte_offset)
    return factory(key, iv_bytes, counter_int, in_block)
