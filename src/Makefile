CC ?= gcc
CFLAGS ?= -Wall -O2
LDFLAGS ?=
LIB ?=

all: tiny

tiny: tiny.o
	$(CC) $(LDFLAGS) -o $@ $^ $(LIB)

tiny.o: tiny.c
	$(CC) $(CFLAGS) -c -o $@ $<

clean:
	rm -f *.o tiny *~
