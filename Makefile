MPICC  ?= mpicc
CFLAGS ?= -O3 -Wall -Wextra -std=c99

bench: src/bench.c src/allreduce_algos.c src/allreduce_algos.h
	$(MPICC) $(CFLAGS) -o $@ src/bench.c src/allreduce_algos.c

test: bench
	mpirun -np 4 ./bench test
	mpirun -np 6 ./bench test

clean:
	rm -f bench

.PHONY: test clean
