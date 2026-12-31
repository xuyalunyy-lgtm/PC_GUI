/* The part of the FreeRTOS API that examples/port_freertos.c calls. It lets
   the tests compile that example without the kernel. */
#ifndef STUDIO_TEST_FREERTOS_H
#define STUDIO_TEST_FREERTOS_H

#include <stdint.h>

typedef long BaseType_t;
typedef unsigned long UBaseType_t;
typedef uint32_t TickType_t;
#define pdTRUE ((BaseType_t)1)
#define portMAX_DELAY ((TickType_t)0xffffffffu)
#define pdMS_TO_TICKS(ms) ((TickType_t)(ms))
#define tskIDLE_PRIORITY ((UBaseType_t)0)

#endif
