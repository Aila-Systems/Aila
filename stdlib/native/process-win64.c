#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <wchar.h>

enum {
    CORE_CELLS = 1048572,
    PACKED_BYTES = 9 * 4096,
    COMMAND_CHARS = 32767,
};

struct child {
    DWORD pid;
    HANDLE process;
    HANDLE job;
    struct child *next;
};

static struct child *children;
static char packed[PACKED_BYTES];

static int windows_error(DWORD status)
{
    switch (status) {
    case ERROR_FILE_NOT_FOUND:
    case ERROR_PATH_NOT_FOUND:
        return -2;
    case ERROR_ACCESS_DENIED:
        return -13;
    case ERROR_INVALID_HANDLE:
        return -9;
    case ERROR_BAD_EXE_FORMAT:
        return -8;
    case ERROR_NOT_ENOUGH_MEMORY:
    case ERROR_OUTOFMEMORY:
        return -12;
    case ERROR_INVALID_PARAMETER:
    case ERROR_INVALID_NAME:
    case ERROR_NO_UNICODE_TRANSLATION:
        return -22;
    case ERROR_INSUFFICIENT_BUFFER:
    case ERROR_FILENAME_EXCED_RANGE:
        return -7;
    default:
        return -5;
    }
}

static bool core_span(int64_t address, int64_t count)
{
    return address >= 0 && address <= CORE_CELLS && count >= 0 && count <= CORE_CELLS - address;
}

static int pack_arguments(const int64_t *args, const int64_t *core)
{
    const int64_t start = args[0];
    const int64_t position = args[1];
    const int64_t count = args[2];
    if (!core_span(start, count) || position < 0 || position > PACKED_BYTES
        || count > PACKED_BYTES - position)
        return -22;
    for (int64_t index = 0; index < count; index++) {
        if (core[start + index] < 0 || core[start + index] > 255)
            return -22;
    }
    for (int64_t index = 0; index < count; index++)
        packed[position + index] = (char)(unsigned char)core[start + index];
    return 0;
}

static int open_pipe(int64_t address, int64_t *core)
{
    if (!core_span(address, 2))
        return -22;
    HANDLE read_end, write_end;
    if (!CreatePipe(&read_end, &write_end, NULL, 0))
        return windows_error(GetLastError());
    core[address] = (intptr_t)read_end;
    core[address + 1] = (intptr_t)write_end;
    return 0;
}

static bool add_chars(wchar_t *line, size_t *used, wchar_t value, size_t count)
{
    if (count > COMMAND_CHARS - 1 - *used)
        return false;
    for (size_t index = 0; index < count; index++)
        line[(*used)++] = value;
    return true;
}

// Use the Windows CRT convention for runs of backslashes before quotes.
// An explicit executable path is also passed separately to CreateProcessW.
static bool quote_argument(wchar_t *line, size_t *used, const wchar_t *argument)
{
    if (*used != 0 && !add_chars(line, used, L' ', 1))
        return false;
    if (!add_chars(line, used, L'"', 1))
        return false;
    size_t slashes = 0;
    while (*argument != L'\0') {
        if (*argument == L'\\') {
            slashes++;
        } else {
            if (*argument == L'"')
                slashes = slashes * 2 + 1;
            if (!add_chars(line, used, L'\\', slashes) || !add_chars(line, used, *argument, 1))
                return false;
            slashes = 0;
        }
        argument++;
    }
    return add_chars(line, used, L'\\', slashes * 2) && add_chars(line, used, L'"', 1);
}

static int command_line(const int64_t *offsets, int64_t count, wchar_t *executable, wchar_t *line)
{
    wchar_t *argument = malloc(COMMAND_CHARS * sizeof(*argument));
    if (argument == NULL)
        return -12;
    size_t used = 0;
    int status = 0;
    packed[32767] = '\0';
    for (int64_t index = 0; index < count; index++) {
        const int64_t offset = offsets[index];
        if (offset < 0 || offset >= 32767) {
            status = -22;
            break;
        }
        const int length = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, packed + offset, -1,
                                                argument, COMMAND_CHARS);
        if (length == 0) {
            status = windows_error(GetLastError());
            break;
        }
        if (index == 0) {
            // The SDK represents an absolute drive path as /C:/directory.
            const wchar_t *path = argument;
            if (length >= 5 && path[0] == L'/' && path[2] == L':' && path[3] == L'/')
                path++;
            if (path[0] == L'\0' || wcschr(path, L'"') != NULL) {
                status = -22;
                break;
            }
            size_t pos = 0;
            while (path[pos] != L'\0') {
                executable[pos] = path[pos] == L'/' ? L'\\' : path[pos];
                pos++;
            }
            executable[pos] = L'\0';
            if (!quote_argument(line, &used, executable)) {
                status = -7;
                break;
            }
        } else if (!quote_argument(line, &used, argument)) {
            status = -7;
            break;
        }
    }
    line[used] = L'\0';
    free(argument);
    return status;
}

static HANDLE std_handle(unsigned index)
{
    const DWORD ids[] = {STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE};
    return GetStdHandle(ids[index]);
}

static int inherit_stream(HANDLE *output, unsigned index, int64_t replacement)
{
    HANDLE source = std_handle(index);
    if (replacement >= 0) {
        source = replacement < 3 ? std_handle((unsigned)replacement) : (HANDLE)(intptr_t)replacement;
        if (source == NULL || source == INVALID_HANDLE_VALUE)
            return -9;
    } else if (source == NULL || source == INVALID_HANDLE_VALUE) {
        SECURITY_ATTRIBUTES attributes = {sizeof(attributes), NULL, TRUE};
        HANDLE fallback = CreateFileW(L"NUL", index == 0 ? GENERIC_READ : GENERIC_WRITE,
                                      FILE_SHARE_READ | FILE_SHARE_WRITE,
                                      &attributes, OPEN_EXISTING,
                                      FILE_ATTRIBUTE_NORMAL, NULL);
        if (fallback == INVALID_HANDLE_VALUE)
            return windows_error(GetLastError());
        *output = fallback;
        return 0;
    }
    HANDLE self = GetCurrentProcess();
    if (!DuplicateHandle(self, source, self, output, 0, TRUE, DUPLICATE_SAME_ACCESS))
        return windows_error(GetLastError());
    return 0;
}

static int launch_child(const wchar_t *executable, wchar_t *line, int redirect, int64_t descriptor,
                        HANDLE job, PROCESS_INFORMATION *process)
{
    HANDLE streams[3] = {NULL, NULL, NULL};
    STARTUPINFOEXW startup = {0};
    startup.StartupInfo.cb = sizeof(startup);
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    int status = 0;
    for (unsigned index = 0; index < 3; index++) {
        status = inherit_stream(&streams[index], index, (int)index == redirect ? descriptor : -1);
        if (status < 0)
            goto done;
    }
    startup.StartupInfo.hStdInput = streams[0];
    startup.StartupInfo.hStdOutput = streams[1];
    startup.StartupInfo.hStdError = streams[2];

    SIZE_T attribute_size = 0;
    InitializeProcThreadAttributeList(NULL, 1, 0, &attribute_size);
    startup.lpAttributeList = malloc(attribute_size);
    if (startup.lpAttributeList == NULL) {
        status = -12;
        goto done;
    }
    if (!InitializeProcThreadAttributeList(startup.lpAttributeList, 1, 0, &attribute_size)) {
        status = windows_error(GetLastError());
        goto done;
    }
    if (!UpdateProcThreadAttribute(startup.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                  streams, sizeof(streams), NULL, NULL)) {
        status = windows_error(GetLastError());
    } else {
        const DWORD flags = EXTENDED_STARTUPINFO_PRESENT | (job != NULL ? CREATE_SUSPENDED : 0);
        // For a bare name Windows searches its executable path. Explicit paths
        // retain the checked application name and avoid command-line parsing.
        const wchar_t *application = wcspbrk(executable, L"\\:") == NULL ? NULL : executable;
        if (!CreateProcessW(application, line, NULL, NULL, TRUE, flags, NULL, NULL,
                            &startup.StartupInfo, process))
            status = windows_error(GetLastError());
    }
    DeleteProcThreadAttributeList(startup.lpAttributeList);

done:
    free(startup.lpAttributeList);
    for (unsigned index = 0; index < 3; index++) {
        if (streams[index] != NULL)
            CloseHandle(streams[index]);
    }
    return status;
}

int64_t ailang_execute_windows_image(const wchar_t *executable, wchar_t *line)
{
    PROCESS_INFORMATION process = {0};
    const int launched = launch_child(executable, line, -1, -1, NULL, &process);
    if (launched < 0)
        return launched;
    CloseHandle(process.hThread);
    DWORD status;
    const BOOL exited = WaitForSingleObject(process.hProcess, INFINITE) == WAIT_OBJECT_0
        && GetExitCodeProcess(process.hProcess, &status);
    const int64_t result = exited ? (int64_t)status : windows_error(GetLastError());
    CloseHandle(process.hProcess);
    return result;
}

static struct child *find_child(int64_t pid)
{
    for (struct child *child = children; child != NULL; child = child->next) {
        if (child->pid == pid)
            return child;
    }
    return NULL;
}

static int64_t wait_child(struct child *child, bool poll)
{
    if (child == NULL)
        return -10;
    const DWORD ready = WaitForSingleObject(child->process, poll ? 0 : INFINITE);
    if (ready == WAIT_TIMEOUT)
        return -115;
    if (ready != WAIT_OBJECT_0)
        return windows_error(GetLastError());
    DWORD status;
    if (!GetExitCodeProcess(child->process, &status))
        return windows_error(GetLastError());
    CloseHandle(child->process);
    if (child->job != NULL)
        CloseHandle(child->job);
    struct child **link = &children;
    while (*link != child)
        link = &(*link)->next;
    *link = child->next;
    free(child);
    return status;
}

static int64_t launch(int64_t operation, const int64_t *args, const int64_t *core)
{
    if (args[1] < 1 || args[1] > 127 || !core_span(args[0], args[1]) || args[2] < -1)
        return -22;
    struct child *slot = malloc(sizeof(*slot));
    if (slot == NULL)
        return -12;
    wchar_t *paths = malloc(2 * COMMAND_CHARS * sizeof(*paths));
    if (paths == NULL) {
        free(slot);
        return -12;
    }
    wchar_t *line = paths + COMMAND_CHARS;
    const int requested_output = operation == 46 ? 1 : 2;
    int status = command_line(core + args[0], args[1], paths, line);
    HANDLE job = NULL;
    PROCESS_INFORMATION process = {0};
    if (status == 0 && operation == 86) {
        job = CreateJobObjectW(NULL, NULL);
        if (job == NULL) {
            status = windows_error(GetLastError());
        } else {
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION info = {0};
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, &info, sizeof(info)))
                status = windows_error(GetLastError());
        }
    }
    if (status == 0)
        status = launch_child(paths, line, requested_output, args[2], job, &process);
    free(paths);

    if (status == 0 && job != NULL) {
        if (!AssignProcessToJobObject(job, process.hProcess) || ResumeThread(process.hThread) == (DWORD)-1) {
            status = windows_error(GetLastError());
            if (!TerminateProcess(process.hProcess, 127))
                status = windows_error(GetLastError());
            else
                WaitForSingleObject(process.hProcess, INFINITE);
        }
    }
    if (process.hThread != NULL)
        CloseHandle(process.hThread);
    if (status < 0) {
        if (process.hProcess != NULL)
            CloseHandle(process.hProcess);
        if (job != NULL)
            CloseHandle(job);
        free(slot);
        return status;
    }
    *slot = (struct child){process.dwProcessId, process.hProcess, job, children};
    children = slot;
    if (operation == 47) {
        const int64_t result = wait_child(slot, false);
        if (result < 0)
            return result;
        ExitProcess((UINT)result);
    }
    return process.dwProcessId;
}

static int stop_child(struct child *child, bool group)
{
    if (child == NULL || (group && child->job == NULL))
        return -3;
    const BOOL terminated = group ? TerminateJobObject(child->job, 137) : TerminateProcess(child->process, 137);
    return terminated ? 0 : windows_error(GetLastError());
}

int64_t ailang_windows_process(int64_t operation, const int64_t *args, int64_t *core)
{
    switch (operation) {
    case 20:
        return pack_arguments(args, core);
    case 31:
        if (args[0] != 0)
            return -38;
        if (args[1] < 0 || args[1] > INT32_MAX)
            return -22;
        Sleep((DWORD)args[1]);
        return 0;
    case 44:
        return open_pipe(args[0], core);
    case 46:
    case 47:
    case 86:
    case 101:
        return launch(operation, args, core);
    case 49:
    case 87:
        if (args[0] <= 0 || args[0] > UINT32_MAX)
            return -22;
        return wait_child(find_child(args[0]), operation == 87);
    case 88:
        if (args[0] <= 0 || args[0] > UINT32_MAX)
            return -22;
        return stop_child(find_child(args[0]), args[1] != 0);
    default:
        return -38;
    }
}
