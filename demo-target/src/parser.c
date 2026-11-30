/*
 * miniparse — a tiny INI/JSON-like parser used as the Repro Agent demo
 * target.
 *
 * HEAD state: this file contains the BUG introduced by the culprit commit
 * "Speed up key parsing". parse_value() copies the value with memcpy() and
 * never checks the value length against VALUE_MAX, so a value longer than
 * VALUE_MAX bytes overruns the heap buffer (ASan: heap-buffer-overflow).
 * The parent commit's safe loop is shown in the git history.
 */
#include <stdlib.h>
#include <string.h>

#include "parser.h"

/* Strip leading spaces/tabs; returns the trimmed start pointer. */
static const char *ltrim(const char *s)
{
    while (*s == ' ' || *s == '\t') {
        s++;
    }
    return s;
}

/* Strip trailing spaces/tabs in place; returns the new end pointer. */
static char *rtrim(char *s)
{
    char *end = s + strlen(s);
    while (end > s && (end[-1] == ' ' || end[-1] == '\t')) {
        end--;
    }
    *end = '\0';
    return s;
}

char *parse_value(const char *line)
{
    const char *eq = strchr(line, '=');
    if (eq == NULL) {
        return NULL;
    }
    const char *start = ltrim(eq + 1);
    /* Length of the value up to end of line. */
    size_t n = strcspn(start, "\r\n");
    char *out = malloc(VALUE_MAX + 1);
    if (out == NULL) {
        return NULL;
    }
    /* BUG: memcpy without checking n <= VALUE_MAX. A long value overruns
     * the heap allocation. The pre-culprit loop checked i < VALUE_MAX. */
    memcpy(out, start, n + 1);
    return out;
}

char *parse_key(const char *line)
{
    const char *eq = strchr(line, '=');
    size_t n = eq != NULL ? (size_t)(eq - line) : strcspn(line, "\r\n");
    char *out = malloc(n + 1);
    if (out == NULL) {
        return NULL;
    }
    memcpy(out, line, n);
    out[n] = '\0';
    return rtrim(out);
}
