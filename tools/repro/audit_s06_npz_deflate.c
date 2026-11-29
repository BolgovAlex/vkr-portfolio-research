#include <stdio.h>
#include <string.h>
#include <zlib.h>

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "--version") == 0) {
        puts(zlibVersion());
        return 0;
    }

    unsigned char input[65536], output[65536];
    z_stream z = {0};
    int status = deflateInit2(&z, Z_DEFAULT_COMPRESSION, Z_DEFLATED, -MAX_WBITS, 8, Z_DEFAULT_STRATEGY);
    if (status != Z_OK) return 1;

    do {
        z.avail_in = (uInt)fread(input, 1, sizeof(input), stdin);
        if (ferror(stdin)) return 2;
        z.next_in = input;
        const int flush = feof(stdin) ? Z_FINISH : Z_NO_FLUSH;
        do {
            z.avail_out = sizeof(output);
            z.next_out = output;
            status = deflate(&z, flush);
            if (status != Z_OK && status != Z_STREAM_END) return 3;
            const size_t bytes = sizeof(output) - z.avail_out;
            if (fwrite(output, 1, bytes, stdout) != bytes) return 4;
        } while (z.avail_out == 0);
    } while (status != Z_STREAM_END);
    return deflateEnd(&z) == Z_OK ? 0 : 5;
}
