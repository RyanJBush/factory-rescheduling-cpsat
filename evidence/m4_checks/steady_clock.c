#define _GNU_SOURCE
#include <time.h>
#include <sys/time.h>
#include <unistd.h>
#include <sys/syscall.h>
static struct timespec b0,m0; static int ready;
__attribute__((constructor)) static void init(void){syscall(SYS_clock_gettime,CLOCK_REALTIME,&b0);syscall(SYS_clock_gettime,CLOCK_MONOTONIC,&m0);ready=1;}
int clock_gettime(clockid_t c,struct timespec*t){if(c!=CLOCK_REALTIME||!ready)return syscall(SYS_clock_gettime,c,t);struct timespec m;syscall(SYS_clock_gettime,CLOCK_MONOTONIC,&m);long n=b0.tv_nsec+m.tv_nsec-m0.tv_nsec;t->tv_sec=b0.tv_sec+m.tv_sec-m0.tv_sec;while(n<0){n+=1000000000;t->tv_sec--;}while(n>=1000000000){n-=1000000000;t->tv_sec++;}t->tv_nsec=n;return 0;}
int gettimeofday(struct timeval*tv,void*z){struct timespec t;clock_gettime(CLOCK_REALTIME,&t);tv->tv_sec=t.tv_sec;tv->tv_usec=t.tv_nsec/1000;return 0;}
time_t time(time_t*p){struct timespec t;clock_gettime(CLOCK_REALTIME,&t);if(p)*p=t.tv_sec;return t.tv_sec;}
