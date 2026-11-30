#ifndef MINIPARSE_PARSER_H
#define MINIPARSE_PARSER_H

#include <stddef.h>

/* Maximum value length accepted by the safe path. The value buffer is
 * allocated with this capacity + 1. */
#define VALUE_MAX 64

/* Parse "key=value" from one line. Returns a malloc'd string, or NULL when
 * the line has no '='. */
char *parse_value(const char *line);

/* Parse "key" (the part before '='). Returns a malloc'd string. */
char *parse_key(const char *line);

#endif
