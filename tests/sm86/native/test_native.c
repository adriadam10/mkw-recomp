// Pieces of the C translator run on given text (test_native.py): argv[1] first X Y Z | hints STAGE | mesh, the
// input on stdin.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "builder.h"

static char in[1 << 20];

int main(int argc, char **argv) {
    static StContext c;
    static StProgram p;
    static StBuilder b;
    size_t n = fread(in, 1, sizeof in - 1, stdin);
    if (setjmp(c.escape)) return printf("unsupported: %s", c.error), 0;
    p.stage = argc > 2 && !strcmp(argv[1], "hints") ? argv[2] : "cs";
    if (!strcmp(argv[1], "first"))
        for (int k = 0; k < 3; k++) p.shape[k] = (unsigned)atoi(argv[2 + k]);
    if (!strcmp(argv[1], "mesh")) {   // sph (32 words), control (216 bytes), the primitive header
        p.has_sph = 1;
        memcpy(p.sph, in, 128);
    }
    st_builder_init(&b, &c, &p);
    if (!strcmp(argv[1], "first")) {
        StLines lines = {0};
        for (char *s = strtok(in, "\n"); s; s = strtok(NULL, "\n")) st_line(&c, &lines, st_str(&c, s));
        int form = 0;
        StLines out = st_first_store(&b, lines, &form);
        printf("%d\n%s", form, st_join(&c, &out, "\n"));
    } else if (!strcmp(argv[1], "hints")) {
        printf("%s", st_int_hints(&b, in, "{\"stage\":\"x\"}"));
    } else {
        Sm86Input given = {.control = in + 128, .control_size = 216, .primitive_header = in + 344,
                           .primitive_header_size = n - 344};
        StMeshOutput m = {0};
        StLines head = {0};
        b.mesh = 1;
        st_line(&c, &head, "#version 460");
        if (!st_mesh_output(&b, &given, &m)) return printf("no layout"), 0;
        StLines cs = st_wrap_head(&b, head, 1, &m), own = st_wrap_head(&b, head, 0, &m);
        printf("%u,%u,%u\n%s\n%s", m.vertices, m.primitives, m.stride, st_join(&c, &cs, "\n"), m.tail);
        if (m.native_tail) printf("\n%s\n%s", st_join(&c, &own, "\n"), m.native_tail);
    }
    return 0;
}
