#ifndef STUDIO_TEST_SEMPHR_H
#define STUDIO_TEST_SEMPHR_H

#include "FreeRTOS.h"

struct QueueDefinition;
typedef struct QueueDefinition *SemaphoreHandle_t;

SemaphoreHandle_t xSemaphoreCreateBinary(void);
SemaphoreHandle_t xSemaphoreCreateMutex(void);
BaseType_t xSemaphoreTake(SemaphoreHandle_t semaphore, TickType_t ticks);
BaseType_t xSemaphoreGive(SemaphoreHandle_t semaphore);

#endif
