#define _GNU_SOURCE
#include "hzos_init.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <unistd.h>

#define MAX_OPS 96
#define MAX_FILE (4 * 1024 * 1024)

enum verb {
  STAGE,           // stage <payload> </dev/path> <octal mode>
  BIND,            // bind <payload> <target file>
  BIND_DIR,        // bind-dir <source dir> <target dir>
  DROP_SERVICE,    // drop-service <rc> <service>
  SERVICE_OPTION,  // service-option <rc> <service> <option ...>
  DROP_LINES,      // drop-lines <file> <text ...>
  REPLACE,         // replace <file> <from> => <to>
  INSERT_AFTER,    // insert-after <file> <text> => <line>
};

static const char *const verb_names[] = {
    "stage",      "bind",    "bind-dir",     "drop-service", "service-option",
    "drop-lines", "replace", "insert-after",
};
#define VERB_COUNT (sizeof(verb_names) / sizeof(verb_names[0]))

struct op {
  enum verb verb;
  bool optional;  // written "?verb": a missing target or an unmatched edit is not a failure
  int line;
  const char *target;  // the path that changes
  const char *arg;     // payload name, source dir, service name or search text
  const char *arg2;    // option, replacement or inserted line
  mode_t mode;
  int payload_fd;
};

static struct op ops[MAX_OPS];
static int op_count;
static int load_failures;

int hz_write_all(int fd, const char *data, size_t len) {
  while (len) {
    ssize_t n = write(fd, data, len);
    if (n < 0 && errno == EINTR) continue;
    if (n <= 0) return n ? errno : EIO;
    data += n;
    len -= n;
  }
  return 0;
}

int hz_read_fd(int fd, struct hz_buf *out) {
  struct stat st;
  *out = (struct hz_buf){0};
  if (fstat(fd, &st)) return errno;
  if (!S_ISREG(st.st_mode)) return EINVAL;
  if (st.st_size > MAX_FILE) return EFBIG;
  char *data = malloc(st.st_size + 1);
  if (!data) return ENOMEM;
  size_t len = 0;
  while (len < (size_t)st.st_size) {
    ssize_t n = pread(fd, data + len, st.st_size - len, len);
    if (n < 0 && errno == EINTR) continue;
    if (n < 0) {
      int err = errno;
      free(data);
      return err;
    }
    if (n == 0) break;
    len += n;
  }
  data[len] = 0;
  *out = (struct hz_buf){data, len};
  return 0;
}

int hz_read_file(const char *path, struct hz_buf *out) {
  int fd = open(path, O_RDONLY | O_CLOEXEC);
  if (fd < 0) return errno;
  int err = hz_read_fd(fd, out);
  close(fd);
  return err;
}

static char *next_word(char **rest) {
  char *p = *rest + strspn(*rest, " \t");
  if (!*p) return NULL;
  char *end = p + strcspn(p, " \t");
  *rest = *end ? end + 1 : end;
  *end = 0;
  return p;
}

// "[sensors=stub tracking=0]" applies its operations when every condition holds.
static bool section_active(char *conditions, int line) {
  char *word;
  while ((word = next_word(&conditions))) {
    char *eq = strchr(word, '=');
    if (eq) *eq = 0;
    if (!eq || !hz_config_get(word)) {
      hz_log(HZ_ERR, "overlay.condition", "line=%d key=%s", line, word);
      load_failures++;
      return false;
    }
    if (!hz_config_is(word, eq + 1)) return false;
  }
  return true;
}

static const char *parse_op(char *text, struct op *op) {
  char *word = next_word(&text);
  op->optional = *word == '?';
  word += op->optional;
  size_t verb = 0;
  while (verb < VERB_COUNT && strcmp(word, verb_names[verb])) verb++;
  if (verb == VERB_COUNT) return "unknown operation";
  op->verb = verb;

  char *first = next_word(&text), *split;
  if (!first) return "missing arguments";
  switch (op->verb) {
    case STAGE:
    case BIND:
    case BIND_DIR:
      op->arg = first;
      op->target = next_word(&text);
      if (!op->target) return "missing target";
      if (op->verb == STAGE) {
        char *mode = next_word(&text), *end = NULL;
        op->mode = mode ? strtoul(mode, &end, 8) : 0;
        if (!mode || *end || op->mode > 0777) return "bad mode";
        if (strncmp(op->target, "/dev/", 5)) return "stage target must be under /dev/";
      }
      if (next_word(&text)) return "trailing arguments";
      break;
    case DROP_SERVICE:
    case SERVICE_OPTION:
      op->target = first;
      op->arg = next_word(&text);
      if (!op->arg) return "missing service";
      op->arg2 = text + strspn(text, " \t");
      if (op->verb == SERVICE_OPTION ? !*op->arg2 : *op->arg2) return "bad service arguments";
      break;
    case DROP_LINES:
      op->target = first;
      op->arg = text + strspn(text, " \t");
      if (!*op->arg) return "missing text";
      break;
    case REPLACE:
    case INSERT_AFTER:
      op->target = first;
      text += strspn(text, " \t");
      split = strstr(text, " =>");  // trailing blanks are gone, so " =>" alone means "delete"
      if (!split || split == text || (split[3] && split[3] != ' ')) return "expected <text> => <text>";
      *split = 0;
      op->arg = text;
      op->arg2 = split + 3 + (split[3] == ' ');
      break;
  }
  if (*op->target != '/' || strstr(op->target, "/../")) return "target must be an absolute path";
  return NULL;
}

void hz_overlay_parse(char *text) {
  bool active = true;
  int number = 0;
  char *next;
  for (char *line = text; line; line = next) {
    number++;
    next = strchr(line, '\n');
    if (next) *next++ = 0;
    line += strspn(line, " \t");
    size_t len = strcspn(line, "\r");
    while (len && (line[len - 1] == ' ' || line[len - 1] == '\t')) len--;
    line[len] = 0;
    if (!len || *line == '#') continue;
    if (*line == '[' && line[len - 1] == ']') {
      line[len - 1] = 0;
      active = section_active(line + 1, number);
      continue;
    }
    struct op op = {.line = number, .payload_fd = -1};
    const char *problem = op_count < MAX_OPS ? parse_op(line, &op) : "too many operations";
    if (problem) {
      hz_log(HZ_ERR, "overlay.syntax", "line=%d reason=\"%s\"", number, problem);
      load_failures++;
    } else if (active) {
      ops[op_count++] = op;
    }
  }
}

void hz_overlay_load(const char *path) {
  struct hz_buf buf;  // stays allocated: the operations point into it
  int err = hz_read_file(path, &buf);
  if (err) {
    hz_log(HZ_WARN, "overlay.missing", "path=%s errno=%d", path, err);
    return;
  }
  hz_overlay_parse(buf.data);
  for (int i = 0; i < op_count; i++) {
    if (ops[i].verb != STAGE && ops[i].verb != BIND) continue;
    char payload[256];
    snprintf(payload, sizeof(payload), HZ_PAYLOAD_DIR "/%s", ops[i].arg);
    ops[i].payload_fd = open(payload, O_RDONLY | O_CLOEXEC);
  }
  hz_log(HZ_INFO, "overlay.loaded", "ops=%d errors=%d", op_count, load_failures);
}

int hz_overlay_count(void) { return op_count; }

static int write_staged(const char *path, const struct hz_buf *buf, mode_t mode) {
  int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0600);
  if (fd < 0) return errno;
  int err = hz_write_all(fd, buf->data, buf->len);
  if (!err && fchmod(fd, mode)) err = errno;
  close(fd);
  return err;
}

// Write the new content next to the other staged files and bind it over the target.
static int bind_content(const struct op *op, const struct hz_buf *buf, const struct stat *target) {
  char staged[128];
  const char *base = strrchr(op->target, '/') + 1;
  snprintf(staged, sizeof(staged), HZ_RUN_DIR "/%03d-%.100s", op->line, base);
  int err = write_staged(staged, buf, target->st_mode & 07777);
  if (err) return err;
  if (chown(staged, target->st_uid, target->st_gid)) return errno;
  return mount(staged, op->target, NULL, MS_BIND, NULL) ? errno : 0;
}

static int edit(const struct op *op, const struct hz_buf *in, struct hz_buf *out) {
  switch (op->verb) {
    case DROP_SERVICE: return hz_drop_service(in, op->arg, out);
    case SERVICE_OPTION: return hz_service_option(in, op->arg, op->arg2, out);
    case DROP_LINES: return hz_drop_lines(in, op->arg, out);
    case REPLACE: return hz_replace(in, op->arg, op->arg2, out);
    case INSERT_AFTER: return hz_insert_after(in, op->arg, op->arg2, out);
    default: return -1;
  }
}

static int apply(const struct op *op) {
  if (op->verb == BIND_DIR)
    return mount(op->arg, op->target, NULL, MS_BIND | MS_REC, NULL) ? errno : 0;

  struct hz_buf in = {0}, out = {0};
  struct stat st;
  int err;
  if (op->verb == STAGE || op->verb == BIND) {
    if (op->payload_fd < 0) return ENODATA;
    if (op->verb == BIND && stat(op->target, &st)) return errno;
    if ((err = hz_read_fd(op->payload_fd, &in))) return err;
    err = op->verb == STAGE ? write_staged(op->target, &in, op->mode) : bind_content(op, &in, &st);
    free(in.data);
    return err;
  }

  if (stat(op->target, &st)) return errno;
  if ((err = hz_read_file(op->target, &in))) return err;
  int matches = edit(op, &in, &out);
  if (matches < 0) err = ENOMEM;
  else if (matches == 0) err = ENOMSG;  // nothing to edit; do not bind an identical copy
  else err = bind_content(op, &out, &st);
  free(in.data);
  free(out.data);
  return err;
}

struct hz_result hz_overlay_apply(void) {
  struct hz_result result = {.failed = load_failures};
  if (mkdir(HZ_RUN_DIR, 0755) && errno != EEXIST)
    hz_log(HZ_ERR, "overlay.rundir", "path=%s errno=%d", HZ_RUN_DIR, errno);
  for (int i = 0; i < op_count; i++) {
    const struct op *op = &ops[i];
    int err = apply(op);
    bool skipped = err && op->optional && (err == ENOENT || err == ENOMSG || err == ENODATA);
    if (!err) result.ok++;
    else if (skipped) result.skipped++;
    else result.failed++;
    hz_log(err && !skipped ? HZ_ERR : HZ_INFO, "overlay.op", "line=%d op=%s target=%s result=%s errno=%d",
           op->line, verb_names[op->verb], op->target, !err ? "ok" : skipped ? "skipped" : "failed", err);
  }
  return result;
}
