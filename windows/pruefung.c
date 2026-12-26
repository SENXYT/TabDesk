// Selbsttest: Läuft der Übersetzer für 32-Bit und 64-Bit? Gibt „TabDesk-Test 64 Bit ok“ aus. Bauen: siehe bauen.sh
#include <windows.h>
#include <math.h>
#include <stdio.h>

static volatile LONG counter;
static DWORD WINAPI work(void *unused) {
    for (int i = 0; i < 20000; i++) InterlockedIncrement(&counter);
    return 0;
}

int main(void) {
    HANDLE threads[4];
    volatile double sum = 0;
    for (int i = 0; i < 4; i++) threads[i] = CreateThread(0, 0, work, 0, 0, 0);
    WaitForMultipleObjects(4, threads, TRUE, INFINITE);
    for (int i = 1; i <= 1000; i++) sum += sin(i) / i;
    BOOL ok = counter == 80000 && fabs(sum - 1.0702) < 0.01;
    printf("TabDesk-Test %d Bit %s\n", (int)sizeof(void *) * 8, ok ? "ok" : "rechnet falsch");
    return !ok;
}
