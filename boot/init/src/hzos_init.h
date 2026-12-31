// HZOS first-stage boot shim: shared declarations. See ../README.md for the design.
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <sys/types.h>

#define HZ_CONFIG_PATH "/etc/hzos/boot.cfg"
#define HZ_MANIFEST_PATH "/etc/hzos/overlay.cfg"
#define HZ_PAYLOAD_DIR "/etc/hzos/payload"
#define HZ_REAL_INIT "/init.real"
#define HZ_CMDLINE_PREFIX "androidboot.hzos."

// Paths below live in the /dev tmpfs, which first-stage init moves into the new root.
#define HZ_RUN_DIR "/dev/hzos"
#define HZ_STATUS_PATH HZ_RUN_DIR "/status"
#define HZ_BOOT_OK_PATH HZ_RUN_DIR "/boot_ok"

// ---- log.c: one "hzos-init: <event> key=value ..." line per event, to the kernel log ----

enum hz_level { HZ_ERR = 3, HZ_WARN = 4, HZ_INFO = 6 };

void hz_log_open(void);
void hz_log(enum hz_level level, const char *event, const char *fmt, ...)
    __attribute__((format(printf, 3, 4)));

// ---- text.c: pure text edits. Each returns the number of matches, or -1 on ENOMEM ----

struct hz_buf {
  char *data;
  size_t len;
};

int hz_drop_service(const struct hz_buf *in, const char *service, struct hz_buf *out);
int hz_service_option(const struct hz_buf *in, const char *service, const char *option,
                      struct hz_buf *out);
int hz_drop_lines(const struct hz_buf *in, const char *needle, struct hz_buf *out);
int hz_insert_after(const struct hz_buf *in, const char *needle, const char *line,
                    struct hz_buf *out);
int hz_replace(const struct hz_buf *in, const char *from, const char *to, struct hz_buf *out);

// ---- config.c ----

void hz_config_load(const char *path, int proc_fd);
void hz_config_parse(char *text);
void hz_config_parse_cmdline(char *text);
const char *hz_config_get(const char *key);
int hz_config_int(const char *key);
bool hz_config_is(const char *key, const char *value);
// Write "key=value" lines for every setting.
void hz_config_dump(int fd);

// ---- overlay.c ----

struct hz_result {
  int ok, skipped, failed;
};

// Parse the manifest and open its payloads. Must run before first-stage init frees the ramdisk.
void hz_overlay_load(const char *path);
void hz_overlay_parse(char *text);
int hz_overlay_count(void);
// Apply every loaded operation. The caller has already chrooted into the target root.
struct hz_result hz_overlay_apply(void);

// ---- handoff.c ----

// Fork the overlay worker. Returns once it is safe to exec the real init.
void hz_handoff_start(int proc_fd);
// Fork a process that reboots unless HZ_BOOT_OK_PATH exists after `seconds`.
void hz_deadman_start(int proc_fd, int seconds);

// ---- io helpers (overlay.c) ----

int hz_write_all(int fd, const char *data, size_t len);
// Read a whole regular file, NUL-terminated. Returns 0 or an errno value.
int hz_read_fd(int fd, struct hz_buf *out);
int hz_read_file(const char *path, struct hz_buf *out);
