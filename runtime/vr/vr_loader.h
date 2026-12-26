// Finds the system's OpenXR runtime (SteamVR, Meta, Monado...) and opens it without Khronos' loader library, which
// Windows does not come with.
#pragma once
#include <stddef.h>

#include "openxr.h"
#include "openxr_loader_negotiation.h"

// The path of the library a runtime manifest (JSON text of the file at path) names, relative ones from its folder; 0
// when there is none. fn: the name of its negotiation function ("functions" may rename it).
int vr_manifest_read(const char *json, const char *path, char *lib, size_t nlib, char *fn, size_t nfn);
// The runtime's xrGetInstanceProcAddr, NULL when there is none (why: the reason, for the log).
PFN_xrGetInstanceProcAddr vr_runtime_load(char *why, size_t n);
