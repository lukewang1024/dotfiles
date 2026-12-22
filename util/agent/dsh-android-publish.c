#include <node_api.h>
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

/* Publish an already-synced file atomically without replacing an existing log. */
static napi_value publish(napi_env env, napi_callback_info info) {
  size_t argc = 2, a_len = 0, b_len = 0;
  napi_value args[2], result;
  if (napi_get_cb_info(env, info, &argc, args, NULL, NULL) != napi_ok || argc != 2 ||
      napi_get_value_string_utf8(env, args[0], NULL, 0, &a_len) != napi_ok ||
      napi_get_value_string_utf8(env, args[1], NULL, 0, &b_len) != napi_ok) {
    napi_throw_type_error(env, NULL, "expected two paths");
    return NULL;
  }
  char *a = malloc(a_len + 1), *b = malloc(b_len + 1);
  if (!a || !b) { free(a); free(b); napi_throw_error(env, NULL, "out of memory"); return NULL; }
  if (napi_get_value_string_utf8(env, args[0], a, a_len + 1, &a_len) != napi_ok ||
      napi_get_value_string_utf8(env, args[1], b, b_len + 1, &b_len) != napi_ok) {
    free(a); free(b); napi_throw_error(env, NULL, "could not read paths"); return NULL;
  }
  if (strlen(a) != a_len || strlen(b) != b_len) {
    free(a); free(b); napi_throw_type_error(env, NULL, "path contains NUL"); return NULL;
  }
  int rc = syscall(__NR_renameat2, AT_FDCWD, a, AT_FDCWD, b, 1 /* RENAME_NOREPLACE */);
  int error = rc == 0 ? 0 : errno;
  free(a); free(b);
  if (napi_create_int32(env, error, &result) != napi_ok) return NULL;
  return result;
}

NAPI_MODULE_INIT() {
  napi_value fn;
  if (napi_create_function(env, "publish", NAPI_AUTO_LENGTH, publish, NULL, &fn) != napi_ok ||
      napi_set_named_property(env, exports, "publish", fn) != napi_ok) return NULL;
  return exports;
}
