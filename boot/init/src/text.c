#define _GNU_SOURCE
#include "hzos_init.h"

#include <stdlib.h>
#include <string.h>

static int append(struct hz_buf *out, size_t *cap, const char *data, size_t len) {
  if (out->len + len + 1 > *cap) {
    size_t want = (out->len + len + 1) * 2;
    char *grown = realloc(out->data, want);
    if (!grown) return -1;
    out->data = grown;
    *cap = want;
  }
  memcpy(out->data + out->len, data, len);
  out->len += len;
  out->data[out->len] = 0;
  return 0;
}

static size_t line_length(const char *p, const char *end) {
  const char *nl = memchr(p, '\n', end - p);
  return nl ? (size_t)(nl + 1 - p) : (size_t)(end - p);
}

// Copy the idx-th whitespace-separated token of a line.
static bool token(const char *line, size_t len, int idx, char *out, size_t cap) {
  const char *p = line, *end = line + len;
  for (;; idx--) {
    while (p < end && strchr(" \t\r\n", *p)) p++;
    const char *start = p;
    while (p < end && !strchr(" \t\r\n", *p)) p++;
    if (p == start) return false;
    if (idx) continue;
    if ((size_t)(p - start) >= cap) return false;
    memcpy(out, start, p - start);
    out[p - start] = 0;
    return true;
  }
}

static bool continues(const char *line, size_t len) {
  while (len && strchr("\r\n", line[len - 1])) len--;
  return len && line[len - 1] == '\\';
}

static bool starts_section(const char *line, size_t len) {
  char word[16];
  return token(line, len, 0, word, sizeof(word)) &&
         (!strcmp(word, "service") || !strcmp(word, "on") || !strcmp(word, "import"));
}

static bool is_service(const char *line, size_t len, const char *service) {
  char word[256];
  return token(line, len, 0, word, sizeof(word)) && !strcmp(word, "service") &&
         token(line, len, 1, word, sizeof(word)) && !strcmp(word, service);
}

static int finish(struct hz_buf *out, int matches) {
  if (matches < 0) {
    free(out->data);
    *out = (struct hz_buf){0};
  }
  return matches;
}

// An init.rc section runs until the next service/on/import keyword, so blank lines and comments
// inside a block do not end it.
int hz_drop_service(const struct hz_buf *in, const char *service, struct hz_buf *out) {
  const char *p = in->data, *end = p + in->len;
  size_t cap = 0;
  int matches = 0;
  bool dropping = false, continued = false;
  *out = (struct hz_buf){0};
  if (append(out, &cap, "", 0)) return finish(out, -1);
  while (p < end) {
    size_t len = line_length(p, end);
    if (!continued && starts_section(p, len)) {
      dropping = is_service(p, len, service);
      matches += dropping;
    }
    continued = continues(p, len);
    if (!dropping && append(out, &cap, p, len)) return finish(out, -1);
    p += len;
  }
  return matches;
}

int hz_service_option(const struct hz_buf *in, const char *service, const char *option,
                      struct hz_buf *out) {
  const char *p = in->data, *end = p + in->len;
  size_t cap = 0;
  int matches = 0;
  bool pending = false, continued = false;
  *out = (struct hz_buf){0};
  if (append(out, &cap, "", 0)) return finish(out, -1);
  while (p < end) {
    size_t len = line_length(p, end);
    if (!continued && is_service(p, len, service)) pending = true;
    continued = continues(p, len);
    if (append(out, &cap, p, len)) return finish(out, -1);
    if (pending && !continued) {
      if ((p[len - 1] != '\n' && append(out, &cap, "\n", 1)) || append(out, &cap, "    ", 4) ||
          append(out, &cap, option, strlen(option)) || append(out, &cap, "\n", 1))
        return finish(out, -1);
      pending = false;
      matches++;
    }
    p += len;
  }
  return matches;
}

int hz_drop_lines(const struct hz_buf *in, const char *needle, struct hz_buf *out) {
  const char *p = in->data, *end = p + in->len;
  size_t cap = 0;
  int matches = 0;
  *out = (struct hz_buf){0};
  if (append(out, &cap, "", 0)) return finish(out, -1);
  while (p < end) {
    size_t len = line_length(p, end);
    if (memmem(p, len, needle, strlen(needle)))
      matches++;
    else if (append(out, &cap, p, len))
      return finish(out, -1);
    p += len;
  }
  return matches;
}

int hz_insert_after(const struct hz_buf *in, const char *needle, const char *line,
                    struct hz_buf *out) {
  const char *p = in->data, *end = p + in->len;
  size_t cap = 0;
  int matches = 0;
  *out = (struct hz_buf){0};
  if (append(out, &cap, "", 0)) return finish(out, -1);
  while (p < end) {
    size_t len = line_length(p, end);
    if (append(out, &cap, p, len)) return finish(out, -1);
    if (!matches && memmem(p, len, needle, strlen(needle))) {
      if ((p[len - 1] != '\n' && append(out, &cap, "\n", 1)) ||
          append(out, &cap, line, strlen(line)) || append(out, &cap, "\n", 1))
        return finish(out, -1);
      matches = 1;
    }
    p += len;
  }
  return matches;
}

int hz_replace(const struct hz_buf *in, const char *from, const char *to, struct hz_buf *out) {
  const char *p = in->data, *end = p + in->len;
  size_t cap = 0, from_len = strlen(from);
  int matches = 0;
  *out = (struct hz_buf){0};
  if (append(out, &cap, "", 0)) return finish(out, -1);
  const char *hit;
  while (from_len && (hit = memmem(p, end - p, from, from_len))) {
    if (append(out, &cap, p, hit - p) || append(out, &cap, to, strlen(to))) return finish(out, -1);
    p = hit + from_len;
    matches++;
  }
  if (append(out, &cap, p, end - p)) return finish(out, -1);
  return matches;
}
