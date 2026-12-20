CXXFLAGS ?= -O3 -Wall -Wextra
PKGS = freetype2 fontconfig glib-2.0

engine: engine.cpp
	$(CXX) $(CXXFLAGS) -std=c++20 $< -o $@ $(shell pkg-config --cflags --libs $(PKGS))

run: engine
	python3 handwriting.py

bench: engine
	python3 bench.py

.PHONY: run bench
