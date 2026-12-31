#define _GNU_SOURCE
#include "hzos_init.h"

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

// choices: "a|b|c" for an enum, "#" for a non-negative integer, NULL for free text.
static struct setting {
  const char *key;
  const char *choices;
  char value[96];
} settings[] = {
    {"enabled", "0|1", "1"},
    {"handoff", "trace|poll", "trace"},
    {"target_dm", NULL, "system_gsi"},
    {"overlay_timeout_ms", "#", "20000"},
    {"deadman_sec", "#", "0"},
    {"sensors", "stock|shim|stub", "stock"},
    {"tracking", "0|1", "1"},
    {"vendor_wifi", "0|1", "1"},
    {"wifi_feature", "0|1", "0"},
    {"bootanim", "0|1", "0"},
    {"vendor_policy", "stock|compat", "stock"},
    {"vendor_fixups", "0|1", "1"},
    {"apex_helper", "0|1", "0"},
    {"data", "stock|plain", "stock"},
};
#define SETTING_COUNT (sizeof(settings) / sizeof(settings[0]))

static struct setting *find(const char *key) {
  for (size_t i = 0; i < SETTING_COUNT; i++)
    if (!strcmp(settings[i].key, key)) return &settings[i];
  return NULL;
}

static bool allowed(const struct setting *s, const char *value) {
  size_t len = strlen(value);
  if (len == 0 || len >= sizeof(s->value)) return false;
  if (!s->choices) return true;
  if (!strcmp(s->choices, "#")) return len < 8 && strspn(value, "0123456789") == len;
  for (const char *p = s->choices;;) {
    size_t n = strcspn(p, "|");
    if (n == len && !memcmp(p, value, n)) return true;
    if (!p[n]) return false;
    p += n + 1;
  }
}

// A bad setting is logged and ignored: a typo must not decide whether the headset boots.
static void set(const char *source, const char *key, const char *value) {
  struct setting *s = find(key);
  if (!s) {
    hz_log(HZ_WARN, "config.unknown", "source=%s key=%s", source, key);
  } else if (!allowed(s, value)) {
    hz_log(HZ_WARN, "config.invalid", "source=%s key=%s value=%s keeping=%s", source, key, value,
           s->value);
  } else {
    strcpy(s->value, value);
  }
}

static char *trim(char *s) {
  while (isspace((unsigned char)*s)) s++;
  char *end = s + strlen(s);
  while (end > s && isspace((unsigned char)end[-1])) *--end = 0;
  return s;
}

void hz_config_parse(char *text) {
  char *save = NULL;
  for (char *line = strtok_r(text, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
    line = trim(line);
    if (!*line || *line == '#') continue;
    char *eq = strchr(line, '=');
    if (!eq) {
      hz_log(HZ_WARN, "config.syntax", "line=\"%s\"", line);
      continue;
    }
    *eq = 0;
    set("file", trim(line), trim(eq + 1));
  }
}

void hz_config_parse_cmdline(char *text) {
  char *save = NULL;
  size_t prefix = strlen(HZ_CMDLINE_PREFIX);
  for (char *arg = strtok_r(text, " \n", &save); arg; arg = strtok_r(NULL, " \n", &save)) {
    if (strncmp(arg, HZ_CMDLINE_PREFIX, prefix)) continue;
    char *eq = strchr(arg, '=');
    if (!eq) continue;
    *eq = 0;
    set("cmdline", arg + prefix, eq + 1);
  }
}

void hz_config_load(const char *path, int proc_fd) {
  struct hz_buf buf;
  int err = hz_read_file(path, &buf);
  if (err) {
    hz_log(HZ_WARN, "config.missing", "path=%s errno=%d", path, err);
  } else {
    hz_config_parse(buf.data);
    free(buf.data);
  }
  int fd = openat(proc_fd, "cmdline", O_RDONLY | O_CLOEXEC);
  if (fd < 0) return;
  char cmdline[4096];
  ssize_t n = read(fd, cmdline, sizeof(cmdline) - 1);
  close(fd);
  if (n <= 0) return;
  cmdline[n] = 0;
  hz_config_parse_cmdline(cmdline);
}

const char *hz_config_get(const char *key) {
  struct setting *s = find(key);
  return s ? s->value : NULL;
}

int hz_config_int(const char *key) {
  const char *value = hz_config_get(key);
  return value ? atoi(value) : 0;
}

bool hz_config_is(const char *key, const char *value) {
  const char *current = hz_config_get(key);
  return current && !strcmp(current, value);
}

void hz_config_dump(int fd) {
  for (size_t i = 0; i < SETTING_COUNT; i++)
    dprintf(fd, "%s=%s\n", settings[i].key, settings[i].value);
}
