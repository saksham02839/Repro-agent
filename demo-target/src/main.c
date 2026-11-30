/*
 * miniparse CLI: reads a config file and prints parsed key=value lines.
 *
 * Usage:
 *   miniparse <file.ini>           parse a config file
 *   miniparse --threads <n>        stress the racy global counter (TSan demo)
 */
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "parser.h"

/* Scenario B (best effort): a global counter incremented from many threads
 * without a lock. Under TSan this is a data race; the final check also
 * fails whenever the race loses updates. */
static int g_counter = 0;

static void *worker(void *arg)
{
    long n = (long)arg;
    for (long i = 0; i < n; i++) {
        g_counter++;
    }
    return NULL;
}

static int run_threads(int n)
{
    pthread_t *threads = calloc((size_t)n, sizeof(pthread_t));
    if (threads == NULL) {
        return 1;
    }
    for (int i = 0; i < n; i++) {
        if (pthread_create(&threads[i], NULL, worker, (void *)(long)n) != 0) {
            free(threads);
            return 1;
        }
    }
    for (int i = 0; i < n; i++) {
        pthread_join(threads[i], NULL);
    }
    free(threads);
    int expected = n * n;
    printf("counter=%d expected=%d\n", g_counter, expected);
    return g_counter == expected ? 0 : 1;
}

static int parse_file(const char *path)
{
    FILE *fh = fopen(path, "r");
    if (fh == NULL) {
        fprintf(stderr, "cannot open %s\n", path);
        return 1;
    }
    char line[4096];
    int failures = 0;
    while (fgets(line, sizeof(line), fh) != NULL) {
        /* Strip the trailing newline for parsing. */
        line[strcspn(line, "\r\n")] = '\0';
        if (line[0] == '\0' || line[0] == '#' || line[0] == ';') {
            continue;  /* blank or comment */
        }
        if (line[0] == '[') {
            /* Section header — echoed for readability. */
            printf("%s\n", line);
            continue;
        }
        char *key = parse_key(line);
        char *value = parse_value(line);
        if (key == NULL || value == NULL) {
            fprintf(stderr, "skip malformed line: %s\n", line);
            free(key);
            free(value);
            failures++;
            continue;
        }
        printf("%s=%s\n", key, value);
        free(key);
        free(value);
    }
    fclose(fh);
    return failures == 0 ? 0 : 1;
}

int main(int argc, char **argv)
{
    if (argc >= 3 && strcmp(argv[1], "--threads") == 0) {
        return run_threads(atoi(argv[2]));
    }
    if (argc == 2) {
        return parse_file(argv[1]);
    }
    fprintf(stderr, "usage: %s <file.ini> | --threads <n>\n", argv[0]);
    return 2;
}
