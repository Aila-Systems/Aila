#define _POSIX_C_SOURCE 200809L
#include <dlfcn.h>
#include <errno.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <pthread.h>
#include <stdint.h>
#include <string.h>

enum { PROVIDER_INFO, DERIVE_PUBLIC, SIGN, VERIFY };
enum { KEY_BYTES = 32, SIGNATURE_BYTES = 64, MESSAGE_LIMIT = 65536, VERSION_LIMIT = 256 };

struct Api {
    __typeof__(OPENSSL_version_major) *version_major;
    __typeof__(OpenSSL_version) *version;
    __typeof__(EVP_SIGNATURE_fetch) *signature_fetch;
    __typeof__(EVP_SIGNATURE_free) *signature_free;
    __typeof__(EVP_KEYMGMT_fetch) *keymgmt_fetch;
    __typeof__(EVP_KEYMGMT_free) *keymgmt_free;
    __typeof__(EVP_PKEY_new_raw_private_key_ex) *private_key;
    __typeof__(EVP_PKEY_new_raw_public_key_ex) *public_key;
    __typeof__(EVP_PKEY_get_raw_public_key) *public_bytes;
    __typeof__(EVP_PKEY_free) *key_free;
    __typeof__(EVP_MD_CTX_new) *context_new;
    __typeof__(EVP_MD_CTX_free) *context_free;
    __typeof__(EVP_DigestSignInit_ex) *sign_init;
    __typeof__(EVP_DigestSign) *sign;
    __typeof__(EVP_DigestVerifyInit_ex) *verify_init;
    __typeof__(EVP_DigestVerify) *verify;
};

static int bind_api(struct Api *api, void *library)
{
#define LOAD(field, symbol) do { \
    api->field = dlsym(library, #symbol); \
    if (api->field == NULL) return 0; \
} while (0)
    LOAD(version_major, OPENSSL_version_major);
    LOAD(version, OpenSSL_version);
    LOAD(signature_fetch, EVP_SIGNATURE_fetch);
    LOAD(signature_free, EVP_SIGNATURE_free);
    LOAD(keymgmt_fetch, EVP_KEYMGMT_fetch);
    LOAD(keymgmt_free, EVP_KEYMGMT_free);
    LOAD(private_key, EVP_PKEY_new_raw_private_key_ex);
    LOAD(public_key, EVP_PKEY_new_raw_public_key_ex);
    LOAD(public_bytes, EVP_PKEY_get_raw_public_key);
    LOAD(key_free, EVP_PKEY_free);
    LOAD(context_new, EVP_MD_CTX_new);
    LOAD(context_free, EVP_MD_CTX_free);
    LOAD(sign_init, EVP_DigestSignInit_ex);
    LOAD(sign, EVP_DigestSign);
    LOAD(verify_init, EVP_DigestVerifyInit_ex);
    LOAD(verify, EVP_DigestVerify);
#undef LOAD
    return 1;
}

static struct Api openssl;
static const char *provider_version;
static pthread_once_t provider_once = PTHREAD_ONCE_INIT;

static void load_provider(void)
{
    void *library = dlopen("libcrypto.so.3", RTLD_NOW | RTLD_LOCAL);
    if (library != NULL) {
        if (bind_api(&openssl, library) && openssl.version_major() == 3) {
            provider_version = openssl.version(OPENSSL_VERSION);
            if (provider_version != NULL) return;
        }
        dlclose(library);
    }
}

static int available(const struct Api *api)
{
    EVP_SIGNATURE *signature = api->signature_fetch(NULL, "ED25519", NULL);
    EVP_KEYMGMT *key = api->keymgmt_fetch(NULL, "ED25519", NULL);
    const int supported = signature != NULL && key != NULL;
    api->signature_free(signature);
    api->keymgmt_free(key);
    return supported;
}

static int64_t public_key(const struct Api *api, const uint8_t *seed, uint8_t *output)
{
    EVP_PKEY *key = api->private_key(NULL, "ED25519", NULL, seed, KEY_BYTES);
    if (key == NULL) return -EIO;
    size_t length = KEY_BYTES;
    const int ok = api->public_bytes(key, output, &length);
    api->key_free(key);
    return ok == 1 && length == KEY_BYTES ? KEY_BYTES : -EIO;
}

static int64_t sign(const struct Api *api, const uint8_t *seed, const uint8_t *message,
                    size_t message_size, uint8_t *output)
{
    EVP_PKEY *key = api->private_key(NULL, "ED25519", NULL, seed, KEY_BYTES);
    if (key == NULL) return -EIO;
    EVP_MD_CTX *context = api->context_new();
    int result = -ENOMEM;
    if (context != NULL) {
        size_t length = SIGNATURE_BYTES;
        result = -EIO;
        // PureEd25519 is a one-shot operation with no external digest.
        if (api->sign_init(context, NULL, NULL, NULL, NULL, key, NULL) == 1
            && api->sign(context, output, &length, message, message_size) == 1
            && length == SIGNATURE_BYTES) result = SIGNATURE_BYTES;
    }
    api->context_free(context);
    api->key_free(key);
    return result;
}

static int64_t verify(const struct Api *api, const uint8_t *key_bytes, const uint8_t *signature,
                      const uint8_t *message, size_t message_size, uint8_t *output)
{
    EVP_PKEY *key = api->public_key(NULL, "ED25519", NULL, key_bytes, KEY_BYTES);
    if (key == NULL) return -EIO;
    EVP_MD_CTX *context = api->context_new();
    int result = -ENOMEM;
    if (context != NULL) {
        result = -EIO;
        if (api->verify_init(context, NULL, NULL, NULL, NULL, key, NULL) == 1) {
            const int status = api->verify(context, signature, SIGNATURE_BYTES, message, message_size);
            if (status == 0 || status == 1) {
                output[0] = (uint8_t)status;
                result = 1;
            }
        }
    }
    api->context_free(context);
    api->key_free(key);
    return result;
}

int64_t ailang_bytes_v1(const uint8_t *input, size_t size, uint8_t *output, size_t capacity)
{
    if (size < 1 || capacity > VERSION_LIMIT + 1) return -EINVAL;
    if (pthread_once(&provider_once, load_provider) != 0 || provider_version == NULL) return -ENOSYS;
    const struct Api *api = &openssl;
    const int operation = input[0];
    const uint8_t *key = input + 1;
    if (operation == PROVIDER_INFO) {
        if (size != 1) return -EINVAL;
        const size_t length = strnlen(provider_version, VERSION_LIMIT + 1);
        if (length > VERSION_LIMIT || length + 1 > capacity) return -ENOSPC;
        output[0] = (uint8_t)available(api);
        memcpy(output + 1, provider_version, length);
        return (int64_t)(length + 1);
    }
    if (operation < DERIVE_PUBLIC || operation > VERIFY || !available(api)) return -ENOTSUP;
    if (operation == DERIVE_PUBLIC) {
        if (size != 1 + KEY_BYTES) return -EINVAL;
        if (capacity < KEY_BYTES) return -ENOSPC;
        return public_key(api, key, output);
    }
    if (operation == SIGN) {
        if (size < 1 + KEY_BYTES) return -EINVAL;
        if (size > 1 + KEY_BYTES + MESSAGE_LIMIT) return -E2BIG;
        if (capacity < SIGNATURE_BYTES) return -ENOSPC;
        return sign(api, key, key + KEY_BYTES, size - 1 - KEY_BYTES, output);
    }
    if (size < 1 + KEY_BYTES + SIGNATURE_BYTES) return -EINVAL;
    if (size > 1 + KEY_BYTES + SIGNATURE_BYTES + MESSAGE_LIMIT) return -E2BIG;
    if (capacity < 1) return -ENOSPC;
    return verify(api, key, key + KEY_BYTES, key + KEY_BYTES + SIGNATURE_BYTES,
                  size - 1 - KEY_BYTES - SIGNATURE_BYTES, output);
}
