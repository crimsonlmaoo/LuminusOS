// setro NAME VALUE: change an existing read-only property in memory until reboot (root, test GSI only).
// The runtime picks its device profile from ro.product.model, which init derives from the GSI's build.prop.
#include <dirent.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

// bionic's prop_info: serial (length in the top byte), value, then the full name.
struct prop_info {
    _Atomic uint32_t serial;
    char value[92];
    char name[];
};

static int update(const char* path, const char* name, const char* value) {
    int found = 0, fd = open(path, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
    struct stat st;
    if (fd < 0) return 0;
    if (!fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_size > (off_t)sizeof(struct prop_info)) {
        char* map = mmap(NULL, st.st_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        size_t size = strlen(name) + 1;
        for (off_t at = 0; map != MAP_FAILED && at + (off_t)(sizeof(struct prop_info) + size) <= st.st_size; at += 4) {
            struct prop_info* info = (struct prop_info*)(map + at);
            if (memcmp(info->name, name, size)) continue;
            uint32_t serial = atomic_load(&info->serial);
            // Skip a coincidental match and values stored out of line.
            if (serial >> 24 != strnlen(info->value, sizeof(info->value))) continue;
            atomic_store(&info->serial, serial | 1);  // readers wait while the low bit is set
            memset(info->value, 0, sizeof(info->value));
            strcpy(info->value, value);
            atomic_store(&info->serial, (uint32_t)strlen(value) << 24 | ((serial + 2) & 0xfffffe));
            found = 1;
        }
        if (map != MAP_FAILED) munmap(map, st.st_size);
    }
    close(fd);
    return found;
}

int main(int argc, char** argv) {
    if (argc != 3 || strlen(argv[2]) >= 92) return fprintf(stderr, "usage: setro NAME VALUE\n"), 2;
    int found = 0;
    DIR* dir = opendir("/dev/__properties__");
    for (struct dirent* entry; dir && (entry = readdir(dir));) {
        char path[512];
        snprintf(path, sizeof(path), "/dev/__properties__/%s", entry->d_name);
        found |= update(path, argv[1], argv[2]);
    }
    if (!found) fprintf(stderr, "%s not found\n", argv[1]);
    return !found;
}
