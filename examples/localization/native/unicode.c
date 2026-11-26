#define _GNU_SOURCE
#define PCRE2_CODE_UNIT_WIDTH 8
#include <dlfcn.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <pcre2.h>
#include <unicode/ubrk.h>
#include <unicode/ucal.h>
#include <unicode/ucasemap.h>
#include <unicode/uchar.h>
#include <unicode/ucol.h>
#include <unicode/udat.h>
#include <unicode/uloc.h>
#include <unicode/ulocdata.h>
#include <unicode/unorm2.h>
#include <unicode/unum.h>
#include <unicode/ustring.h>
#include <unicode/uversion.h>

enum Operation { INFO = 1, NORMALIZE, GRAPHEMES, LOWER, UPPER, COMPARE, NUMBER, DATE, FIND };
enum { TEXT_LIMIT = 32768, RESULT_LIMIT = 65536, PATTERN_LIMIT = 4096, TAG_LIMIT = 64 };

static struct {
    void *common;
    void *international;
    __typeof__(u_getVersion) *version;
    __typeof__(u_getUnicodeVersion) *unicode_version;
    __typeof__(u_versionToString) *version_text;
    __typeof__(ulocdata_getCLDRVersion) *cldr;
    __typeof__(u_strFromUTF8) *from_utf8;
    __typeof__(u_strToUTF8) *to_utf8;
    __typeof__(unorm2_getNFCInstance) *nfc;
    __typeof__(unorm2_getNFDInstance) *nfd;
    __typeof__(unorm2_getNFKCInstance) *nfkc;
    __typeof__(unorm2_getNFKDInstance) *nfkd;
    __typeof__(unorm2_normalize) *normalize;
    __typeof__(ubrk_open) *break_open;
    __typeof__(ubrk_next) *break_next;
    __typeof__(ubrk_close) *break_close;
    __typeof__(uloc_forLanguageTag) *locale_id;
    __typeof__(uloc_getLanguage) *language;
    __typeof__(uloc_countAvailable) *locale_count;
    __typeof__(uloc_getAvailable) *locale_at;
    __typeof__(ucasemap_open) *case_open;
    __typeof__(ucasemap_close) *case_close;
    __typeof__(ucasemap_utf8ToLower) *lower;
    __typeof__(ucasemap_utf8ToUpper) *upper;
    __typeof__(ucol_open) *compare_open;
    __typeof__(ucol_close) *compare_close;
    __typeof__(ucol_setAttribute) *compare_options;
    __typeof__(ucol_strcollUTF8) *compare;
    __typeof__(unum_open) *number_open;
    __typeof__(unum_close) *number_close;
    __typeof__(unum_formatInt64) *number;
    __typeof__(ucal_open) *calendar_open;
    __typeof__(ucal_close) *calendar_close;
    __typeof__(ucal_setGregorianChange) *gregorian_change;
    __typeof__(udat_open) *date_open;
    __typeof__(udat_close) *date_close;
    __typeof__(udat_setCalendar) *date_calendar;
    __typeof__(udat_format) *date;
} icu;

static struct {
    void *library;
    __typeof__(pcre2_config) *config;
    __typeof__(pcre2_compile_context_create) *compile_context;
    __typeof__(pcre2_compile_context_free) *compile_context_free;
    __typeof__(pcre2_set_parens_nest_limit) *parens_limit;
    __typeof__(pcre2_set_max_pattern_compiled_length) *pattern_limit;
    __typeof__(pcre2_compile) *compile;
    __typeof__(pcre2_code_free) *code_free;
    __typeof__(pcre2_match_data_create_from_pattern) *match_data;
    __typeof__(pcre2_match_data_free) *match_data_free;
    __typeof__(pcre2_match_context_create) *match_context;
    __typeof__(pcre2_match_context_free) *match_context_free;
    __typeof__(pcre2_set_match_limit) *match_limit;
    __typeof__(pcre2_set_depth_limit) *depth_limit;
    __typeof__(pcre2_set_heap_limit) *heap_limit;
    __typeof__(pcre2_match) *match;
    __typeof__(pcre2_get_ovector_pointer) *offsets;
} regex;

#define LABEL_(name) #name
#define LABEL(name) LABEL_(name)
#define LOAD(handle, api, field, name) do { \
    api.field = dlsym(handle, LABEL(name)); \
    if (api.field == NULL) goto unavailable; \
} while (0)

static bool load_icu(void)
{
    if (icu.common != NULL) return true;
    void *common = dlopen("libicuuc.so." U_ICU_VERSION_SHORT, RTLD_NOW | RTLD_LOCAL);
    if (common == NULL) return false;
    void *international = dlopen("libicui18n.so." U_ICU_VERSION_SHORT, RTLD_NOW | RTLD_LOCAL);
    if (international == NULL) goto unavailable;
    LOAD(common, icu, version, u_getVersion);
    LOAD(common, icu, unicode_version, u_getUnicodeVersion);
    LOAD(common, icu, version_text, u_versionToString);
    LOAD(international, icu, cldr, ulocdata_getCLDRVersion);
    LOAD(common, icu, from_utf8, u_strFromUTF8);
    LOAD(common, icu, to_utf8, u_strToUTF8);
    LOAD(common, icu, nfc, unorm2_getNFCInstance);
    LOAD(common, icu, nfd, unorm2_getNFDInstance);
    LOAD(common, icu, nfkc, unorm2_getNFKCInstance);
    LOAD(common, icu, nfkd, unorm2_getNFKDInstance);
    LOAD(common, icu, normalize, unorm2_normalize);
    LOAD(common, icu, break_open, ubrk_open);
    LOAD(common, icu, break_next, ubrk_next);
    LOAD(common, icu, break_close, ubrk_close);
    LOAD(common, icu, locale_id, uloc_forLanguageTag);
    LOAD(common, icu, language, uloc_getLanguage);
    LOAD(common, icu, locale_count, uloc_countAvailable);
    LOAD(common, icu, locale_at, uloc_getAvailable);
    LOAD(common, icu, case_open, ucasemap_open);
    LOAD(common, icu, case_close, ucasemap_close);
    LOAD(common, icu, lower, ucasemap_utf8ToLower);
    LOAD(common, icu, upper, ucasemap_utf8ToUpper);
    LOAD(international, icu, compare_open, ucol_open);
    LOAD(international, icu, compare_close, ucol_close);
    LOAD(international, icu, compare_options, ucol_setAttribute);
    LOAD(international, icu, compare, ucol_strcollUTF8);
    LOAD(international, icu, number_open, unum_open);
    LOAD(international, icu, number_close, unum_close);
    LOAD(international, icu, number, unum_formatInt64);
    LOAD(international, icu, calendar_open, ucal_open);
    LOAD(international, icu, calendar_close, ucal_close);
    LOAD(international, icu, gregorian_change, ucal_setGregorianChange);
    LOAD(international, icu, date_open, udat_open);
    LOAD(international, icu, date_close, udat_close);
    LOAD(international, icu, date_calendar, udat_setCalendar);
    LOAD(international, icu, date, udat_format);
    icu.common = common;
    icu.international = international;
    return true;
unavailable:
    if (international != NULL) dlclose(international);
    dlclose(common);
    return false;
}

static bool load_regex(void)
{
    if (regex.library != NULL) return true;
    void *library = dlopen("libpcre2-8.so.0", RTLD_NOW | RTLD_LOCAL);
    if (library == NULL) return false;
    LOAD(library, regex, config, pcre2_config);
    LOAD(library, regex, compile_context, pcre2_compile_context_create);
    LOAD(library, regex, compile_context_free, pcre2_compile_context_free);
    LOAD(library, regex, parens_limit, pcre2_set_parens_nest_limit);
    LOAD(library, regex, pattern_limit, pcre2_set_max_pattern_compiled_length);
    LOAD(library, regex, compile, pcre2_compile);
    LOAD(library, regex, code_free, pcre2_code_free);
    LOAD(library, regex, match_data, pcre2_match_data_create_from_pattern);
    LOAD(library, regex, match_data_free, pcre2_match_data_free);
    LOAD(library, regex, match_context, pcre2_match_context_create);
    LOAD(library, regex, match_context_free, pcre2_match_context_free);
    LOAD(library, regex, match_limit, pcre2_set_match_limit);
    LOAD(library, regex, depth_limit, pcre2_set_depth_limit);
    LOAD(library, regex, heap_limit, pcre2_set_heap_limit);
    LOAD(library, regex, match, pcre2_match);
    LOAD(library, regex, offsets, pcre2_get_ovector_pointer);
    regex.library = library;
    return true;
unavailable:
    dlclose(library);
    return false;
}
#undef LOAD

struct Request { const uint8_t *data; size_t remaining; };
struct Span { const uint8_t *data; int32_t size; };

static const uint8_t *take(struct Request *request, size_t size)
{
    if (size > request->remaining) return NULL;
    const uint8_t *begin = request->data;
    request->data += size;
    request->remaining -= size;
    return begin;
}

static bool span(struct Request *request, struct Span *value, uint32_t max)
{
    const uint8_t *header = take(request, 2);
    if (header == NULL) return false;
    uint32_t size = header[0] + (uint32_t)header[1] * 256;
    if (size > max) return false;
    const uint8_t *data = take(request, size);
    if (data == NULL) return false;
    *value = (struct Span){data, (int32_t)size};
    return true;
}

static uint32_t u32(const uint8_t *data)
{
    return (uint32_t)data[0] | (uint32_t)data[1] << 8 | (uint32_t)data[2] << 16 | (uint32_t)data[3] << 24;
}

static int64_t i64(const uint8_t *data)
{
    uint64_t bits = u32(data) | (uint64_t)u32(data + 4) << 32;
    int64_t result;
    memcpy(&result, &bits, sizeof(result));
    return result;
}

static void write_u32(uint8_t *target, uint32_t value)
{
    for (size_t i = 0; i < 4; ++i) target[i] = (uint8_t)(value >> (i * 8));
}

static int icu_error(UErrorCode status)
{
    if (U_SUCCESS(status)) return 0;
    if (status == U_BUFFER_OVERFLOW_ERROR) return -ENOSPC;
    if (status == U_MEMORY_ALLOCATION_ERROR) return -ENOMEM;
    if (status == U_INVALID_CHAR_FOUND || status == U_ILLEGAL_CHAR_FOUND || status == U_TRUNCATED_CHAR_FOUND)
        return -EILSEQ;
    if (status == U_ILLEGAL_ARGUMENT_ERROR) return -EINVAL;
    return -EIO;
}

static UChar *utf16(struct Span text, int32_t *size, UErrorCode *status)
{
    UChar *result = malloc(((size_t)text.size + 1) * sizeof(*result));
    if (result == NULL) { *status = U_MEMORY_ALLOCATION_ERROR; return NULL; }
    icu.from_utf8(result, text.size + 1, size, (const char *)text.data, text.size, status);
    if (U_FAILURE(*status)) { free(result); return NULL; }
    return result;
}

static int utf8(const UChar *input, int32_t size, uint8_t *output, size_t capacity)
{
    UErrorCode error = U_ZERO_ERROR;
    int32_t written = 0;
    icu.to_utf8((char *)output, (int32_t)capacity, &written, input, size, &error);
    return U_FAILURE(error) ? icu_error(error) : written;
}

static int info(uint8_t *output, size_t capacity)
{
    UVersionInfo version;
    char icu_version[U_MAX_VERSION_STRING_LENGTH];
    char unicode_version[U_MAX_VERSION_STRING_LENGTH];
    char cldr[U_MAX_VERSION_STRING_LENGTH];
    icu.version(version);
    icu.version_text(version, icu_version);
    icu.unicode_version(version);
    icu.version_text(version, unicode_version);
    UErrorCode error = U_ZERO_ERROR;
    icu.cldr(version, &error);
    if (U_FAILURE(error)) return icu_error(error);
    icu.version_text(version, cldr);
    char regex_version[64] = "unavailable";
    char regex_unicode[32] = "unavailable";
    if (load_regex()) {
        int size = regex.config(PCRE2_CONFIG_VERSION, NULL);
        if (size < 1 || (size_t)size >= sizeof(regex_version)
            || regex.config(PCRE2_CONFIG_VERSION, regex_version) < 0) return -EIO;
        regex_version[strcspn(regex_version, " ")] = 0;
        size = regex.config(PCRE2_CONFIG_UNICODE_VERSION, NULL);
        if (size < 1 || (size_t)size >= sizeof(regex_unicode)
            || regex.config(PCRE2_CONFIG_UNICODE_VERSION, regex_unicode) < 0) return -EIO;
    }
    char result[160];
    int size = snprintf(result, sizeof(result), "ICU %s; Unicode %s; CLDR %s; PCRE2 %s (Unicode %s)",
                        icu_version, unicode_version, cldr, regex_version, regex_unicode);
    if (size < 0 || (size_t)size >= sizeof(result)) return -EIO;
    if ((size_t)size > capacity) return -ENOSPC;
    memcpy(output, result, (size_t)size);
    return size;
}

static int normalize(struct Span text, int form, uint8_t *output, size_t capacity)
{
    UErrorCode error = U_ZERO_ERROR;
    const UNormalizer2 *normalizer;
    switch (form) {
    case 1: normalizer = icu.nfc(&error); break;
    case 2: normalizer = icu.nfd(&error); break;
    case 3: normalizer = icu.nfkc(&error); break;
    case 4: normalizer = icu.nfkd(&error); break;
    default: return -EINVAL;
    }
    if (U_FAILURE(error)) return icu_error(error);
    int32_t size;
    UChar *source = utf16(text, &size, &error);
    if (source == NULL) return icu_error(error);
    int32_t wanted = icu.normalize(normalizer, source, size, NULL, 0, &error);
    int result;
    if (U_FAILURE(error) && error != U_BUFFER_OVERFLOW_ERROR) result = icu_error(error);
    else if ((size_t)wanted > capacity) result = -ENOSPC;
    else {
        UChar *buffer = malloc(((size_t)wanted + 1) * sizeof(*buffer));
        if (buffer == NULL) result = -ENOMEM;
        else {
            error = U_ZERO_ERROR;
            int32_t written = icu.normalize(normalizer, source, size, buffer, wanted + 1, &error);
            result = U_FAILURE(error) ? icu_error(error) : utf8(buffer, written, output, capacity);
            free(buffer);
        }
    }
    free(source);
    return result;
}

static int graphemes(struct Span text, uint8_t *output, size_t capacity)
{
    if (capacity < 4) return -ENOSPC;
    UErrorCode error = U_ZERO_ERROR;
    int32_t size;
    UChar *source = utf16(text, &size, &error);
    if (source == NULL) return icu_error(error);
    UBreakIterator *iterator = icu.break_open(UBRK_CHARACTER, "root", source, size, &error);
    if (U_FAILURE(error)) { free(source); return icu_error(error); }
    uint32_t count = 0;
    while (icu.break_next(iterator) != UBRK_DONE) ++count;
    icu.break_close(iterator);
    free(source);
    write_u32(output, count);
    return 4;
}

static int locale(struct Request *input, char output[ULOC_FULLNAME_CAPACITY])
{
    struct Span text;
    if (!span(input, &text, TAG_LIMIT) || text.size == 0 || memchr(text.data, 0, (size_t)text.size))
        return -EINVAL;
    char tag[TAG_LIMIT + 1];
    memcpy(tag, text.data, (size_t)text.size);
    tag[text.size] = 0;
    if (strcasecmp(tag, "root") == 0 || strcasecmp(tag, "und") == 0) {
        memcpy(output, "root", 5);
        return 0;
    }

    UErrorCode error = U_ZERO_ERROR;
    int32_t parsed = 0;
    icu.locale_id(tag, output, ULOC_FULLNAME_CAPACITY, &parsed, &error);
    if (U_FAILURE(error) || parsed != text.size) return -EINVAL;
    char language[ULOC_LANG_CAPACITY];
    int32_t size = icu.language(output, language, sizeof(language), &error);
    if (U_FAILURE(error) || size == 0) return -EINVAL;
    // Require a language actually shipped with ICU. Region fallback within
    // that language remains available, independently of the host locale.
    int32_t available = icu.locale_count();
    for (int32_t j = 0; j < available; ++j) {
        const char *entry = icu.locale_at(j);
        if (strncmp(entry, language, (size_t)size) == 0 && (entry[size] == 0 || entry[size] == '_'))
            return 0;
    }
    return -ENOENT;
}

static int change_case(bool upper, const char *name, struct Span text, uint8_t *output, size_t capacity)
{
    UErrorCode error = U_ZERO_ERROR;
    UCaseMap *map = icu.case_open(name, 0, &error);
    if (U_FAILURE(error)) return icu_error(error);
    __typeof__(ucasemap_utf8ToLower) *convert = upper ? icu.upper : icu.lower;
    int length = convert(map, (char *)output, (int32_t)capacity, (const char *)text.data, text.size, &error);
    icu.case_close(map);
    return U_FAILURE(error) ? icu_error(error) : length;
}

static int compare(const char *name, struct Span a, struct Span b, uint8_t *output, size_t capacity)
{
    if (capacity < 1) return -ENOSPC;
    UErrorCode error = U_ZERO_ERROR;
    UCollator *collator = icu.compare_open(name, &error);
    if (U_FAILURE(error)) return icu_error(error);
    icu.compare_options(collator, UCOL_NORMALIZATION_MODE, UCOL_ON, &error);
    UCollationResult order = icu.compare(collator, (const char *)a.data, a.size, (const char *)b.data, b.size, &error);
    icu.compare_close(collator);
    if (U_FAILURE(error)) return icu_error(error);
    output[0] = (uint8_t)(order + 1);
    return 1;
}

static int number(const char *name, int64_t value, uint8_t *output, size_t capacity)
{
    UErrorCode error = U_ZERO_ERROR;
    UNumberFormat *format = icu.number_open(UNUM_DECIMAL, NULL, 0, name, NULL, &error);
    if (U_FAILURE(error)) return icu_error(error);
    UChar text[128];
    int32_t length = icu.number(format, value, text, (int32_t)(sizeof(text) / sizeof(text[0])), NULL, &error);
    icu.number_close(format);
    return U_FAILURE(error) ? icu_error(error) : utf8(text, length, output, capacity);
}

static int date(const char *name, int64_t epoch_day, uint8_t *output, size_t capacity)
{
    if (epoch_day < -719162 || epoch_day > 2932896) return -ERANGE;
    static const UChar utc[] = {0x55, 0x54, 0x43};
    UErrorCode error = U_ZERO_ERROR;
    UDateFormat *format = icu.date_open(UDAT_NONE, UDAT_LONG, name, utc, 3, NULL, 0, &error);
    if (U_FAILURE(error)) return icu_error(error);
    UCalendar *calendar = icu.calendar_open(utc, 3, name, UCAL_GREGORIAN, &error);
    if (U_FAILURE(error)) { icu.date_close(format); return icu_error(error); }
    icu.gregorian_change(calendar, -8640000000000000.0, &error);
    if (U_SUCCESS(error)) icu.date_calendar(format, calendar);
    UChar text[512];
    UDate instant = (UDate)(epoch_day * INT64_C(86400000));
    int32_t length = icu.date(format, instant, text, (int32_t)(sizeof(text) / sizeof(text[0])), NULL, &error);
    icu.date_close(format);
    icu.calendar_close(calendar);
    return U_FAILURE(error) ? icu_error(error) : utf8(text, length, output, capacity);
}

static int find(struct Request *input, uint8_t *output, size_t capacity)
{
    struct Span pattern, subject;
    if (!span(input, &pattern, PATTERN_LIMIT) || !span(input, &subject, TEXT_LIMIT)) return -EINVAL;
    const uint8_t *limits = take(input, 8);
    if (limits == NULL || input->remaining != 0) return -EINVAL;
    uint32_t match_limit = u32(limits);
    uint32_t depth_limit = limits[4] + (uint32_t)limits[5] * 256;
    uint32_t heap = limits[6] + (uint32_t)limits[7] * 256;
    if (match_limit < 1 || match_limit > 1000000 || depth_limit < 1 || depth_limit > 1000
        || heap < 1 || heap > 8192) return -EINVAL;
    // The interpreter resets its counter at every candidate start. Bound the
    // combined work even if every byte is a candidate and no match is found.
    uint32_t across_starts = UINT32_C(2000000) / ((uint32_t)subject.size + 1);
    if (match_limit > across_starts) match_limit = across_starts;
    if (capacity < 9) return -ENOSPC;
    if (!load_regex()) return -ENOSYS;
    pcre2_compile_context *compiling = regex.compile_context(NULL);
    if (compiling == NULL) return -ENOMEM;
    if (regex.parens_limit(compiling, 128) != 0 || regex.pattern_limit(compiling, 65536) != 0) {
        regex.compile_context_free(compiling);
        return -EIO;
    }
    int error = 0;
    PCRE2_SIZE offset = 0;
    const uint32_t flags = PCRE2_UTF | PCRE2_UCP | PCRE2_NEVER_BACKSLASH_C;
    pcre2_code *expression = regex.compile(pattern.data, (size_t)pattern.size, flags, &error, &offset, compiling);
    regex.compile_context_free(compiling);
    if (expression == NULL) {
        if (error == PCRE2_ERROR_HEAP_FAILED) return -ENOMEM;
        if (error == PCRE2_ERROR_PARENTHESES_NEST_TOO_DEEP || error == PCRE2_ERROR_PATTERN_TOO_LARGE
            || error == PCRE2_ERROR_PATTERN_COMPILED_SIZE_TOO_BIG) return -E2BIG;
        return -EINVAL;
    }

    int result = -ENOMEM;
    pcre2_match_data *match = regex.match_data(expression, NULL);
    pcre2_match_context *context = regex.match_context(NULL);
    if (match != NULL && context != NULL) {
        result = -EIO;
        if (regex.match_limit(context, match_limit) == 0 && regex.depth_limit(context, depth_limit) == 0
            && regex.heap_limit(context, heap) == 0) {
            int code = regex.match(expression, subject.data, (size_t)subject.size, 0, 0, match, context);
            if (code >= 0) {
                const PCRE2_SIZE *range = regex.offsets(match);
                output[0] = 1;
                write_u32(output + 1, (uint32_t)range[0]);
                write_u32(output + 5, (uint32_t)range[1]);
                result = 9;
            } else if (code == PCRE2_ERROR_NOMATCH) {
                memset(output, 0, 9);
                result = 9;
            } else if (code == PCRE2_ERROR_MATCHLIMIT || code == PCRE2_ERROR_DEPTHLIMIT || code == PCRE2_ERROR_HEAPLIMIT) {
                result = -E2BIG;
            } else if (code == PCRE2_ERROR_NOMEMORY) result = -ENOMEM;
        }
    }
    regex.match_context_free(context);
    regex.match_data_free(match);
    regex.code_free(expression);
    return result;
}

int64_t ailang_bytes_v1(const uint8_t *source, size_t length, uint8_t *output, size_t capacity)
{
    if (length > 2 * TEXT_LIMIT + TAG_LIMIT + 16 || capacity > RESULT_LIMIT) return -E2BIG;
    if (length != 0 && source[0] == FIND) {
        struct Request input = {source + 1, length - 1};
        return find(&input, output, capacity);
    }
    if (!load_icu()) return -ENOSYS;
    if (length == 0) {
        if (capacity < 1) return -ENOSPC;
        output[0] = 1;
        return 1;
    }
    struct Request input = {source + 1, length - 1};
    int operation = source[0];
    struct Span first, second;
    if (operation == INFO && input.remaining == 0) return info(output, capacity);
    if (operation == NORMALIZE) {
        const uint8_t *form = take(&input, 1);
        if (form == NULL || !span(&input, &first, TEXT_LIMIT) || input.remaining != 0) return -EINVAL;
        return normalize(first, *form, output, capacity);
    }
    if (operation == GRAPHEMES) {
        if (!span(&input, &first, TEXT_LIMIT) || input.remaining != 0) return -EINVAL;
        return graphemes(first, output, capacity);
    }
    if (operation < LOWER || operation > DATE) return -EINVAL;
    char name[ULOC_FULLNAME_CAPACITY];
    int selected = locale(&input, name);
    if (selected != 0) return selected;
    if (operation == NUMBER || operation == DATE) {
        const uint8_t *value = take(&input, 8);
        if (value == NULL || input.remaining != 0) return -EINVAL;
        return operation == NUMBER ? number(name, i64(value), output, capacity)
                                   : date(name, i64(value), output, capacity);
    }
    if (!span(&input, &first, TEXT_LIMIT)) return -EINVAL;
    if (operation == COMPARE) {
        if (!span(&input, &second, TEXT_LIMIT) || input.remaining != 0) return -EINVAL;
        return compare(name, first, second, output, capacity);
    }
    if (input.remaining != 0) return -EINVAL;
    return change_case(operation == UPPER, name, first, output, capacity);
}
