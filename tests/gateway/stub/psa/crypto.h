#pragma once
/* Only the PSA streaming subset used by ota_download.c. Host only. */
#include <openssl/evp.h>
#include <stdint.h>
typedef EVP_MD_CTX *psa_hash_operation_t;
#define PSA_ALG_SHA_256 EVP_sha256()
#define PSA_SUCCESS 0
static inline int psa_crypto_init(void) { return 0; }
static inline psa_hash_operation_t psa_hash_operation_init(void) { return NULL; }
static inline int psa_hash_setup(psa_hash_operation_t *p, const EVP_MD *md)
{
    *p = EVP_MD_CTX_new();
    return *p && EVP_DigestInit_ex(*p, md, NULL) == 1 ? 0 : -1;
}
static inline int psa_hash_update(psa_hash_operation_t *p, const uint8_t *data, size_t size)
{
    return EVP_DigestUpdate(*p, data, size) == 1 ? 0 : -1;
}
static inline int psa_hash_abort(psa_hash_operation_t *p)
{
    EVP_MD_CTX_free(*p);
    *p = NULL;
    return 0;
}
static inline int psa_hash_finish(psa_hash_operation_t *p, uint8_t *out, size_t cap, size_t *n)
{
    unsigned count;
    if (cap < 32 || EVP_DigestFinal_ex(*p, out, &count) != 1) return -1;
    *n = count;
    return psa_hash_abort(p);
}
