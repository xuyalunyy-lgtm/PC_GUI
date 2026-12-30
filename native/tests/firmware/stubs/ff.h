/* The part of the FatFs API that the integration starter calls. It lets the
   tests compile the FatFs reader of the starter without the library. */
#ifndef STUDIO_TEST_FF_H
#define STUDIO_TEST_FF_H

typedef unsigned int UINT;
typedef unsigned char BYTE;
typedef unsigned long FSIZE_t;
typedef char TCHAR;
typedef enum { FR_OK, FR_DISK_ERR } FRESULT;
typedef struct {
    FSIZE_t fptr;
} FIL;
#define FA_READ 0x01

FRESULT f_open(FIL *fp, const TCHAR *path, BYTE mode);
FRESULT f_lseek(FIL *fp, FSIZE_t ofs);
FRESULT f_read(FIL *fp, void *buff, UINT btr, UINT *br);
FRESULT f_close(FIL *fp);

#endif
