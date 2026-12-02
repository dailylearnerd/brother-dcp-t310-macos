#include <limits.h>
#include <mach-o/dyld.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char *argv[]) {
    char executable[PATH_MAX];
    char resolved[PATH_MAX];
    uint32_t capacity = sizeof(executable);
    if (_NSGetExecutablePath(executable, &capacity) != 0 || !realpath(executable, resolved)) {
        fputs("Could not locate Pusat Cetak.\n", stderr);
        return 1;
    }
    *strrchr(resolved, '/') = '\0';
    char python[PATH_MAX];
    char script[PATH_MAX];
    if (snprintf(python, sizeof(python), "%s/../Resources/python/bin/python3.12", resolved) >= (int)sizeof(python) ||
        snprintf(script, sizeof(script), "%s/../Resources/launch.py", resolved) >= (int)sizeof(script)) {
        fputs("The application path is too long.\n", stderr);
        return 1;
    }
    // Finder does not load the user's interactive shell profile.
    setenv("PATH", "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin", 1);
    char *arguments[argc + 3];
    arguments[0] = python;
    arguments[1] = "-I";
    arguments[2] = script;
    for (int i = 1; i < argc; ++i) {
        arguments[i + 2] = argv[i];
    }
    arguments[argc + 2] = NULL;
    execv(python, arguments);
    perror("Could not start the bundled Python runtime");
    return 1;
}
