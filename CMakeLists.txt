# SPDX-License-Identifier: GPL-3.0-or-later
# test-arch-iso-builder: tests of the Minerva archiso builder (Python package archiso_creation, unittest, 21 tests).
# The program lives in a SIBLING repository (src-arch-iso-builder); the documentation in doc-arch-iso-builder.
# Nothing is nested; override the paths with the cache variables below.
# These tests only RENDER profiles into temporary folders: they never build an ISO and never need root.
#
#   cmake -S test-arch-iso-builder -B build && ctest --test-dir build --output-on-failure
#
# External requirements of the render tests (same as the original project):
#   - an archiso toolchain: /usr (package archiso) or -DAIC_TOOLCHAIN=<root containing usr/share/archiso>
#   - the profile's `source` folder (~/code/vacamu/14ARP10 or $MINERVA_SOURCE)
#   - the badged binary at <src-arch-iso-builder>/../ownAurRepos/badged-bin/badged-x86_64-unknown-linux-gnu
# Without them the three RenderTests tests fail with a message (as in the original); the others pass.
cmake_minimum_required(VERSION 3.22)
project(archiso_creation_tests NONE)

set(AIC_SRC_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../src-arch-iso-builder" CACHE PATH
    "Path of the program repository (src-arch-iso-builder)")
set(AIC_DOC_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../doc-arch-iso-builder" CACHE PATH
    "Path of the documentation repository (doc-arch-iso-builder)")
set(AIC_TOOLCHAIN "" CACHE PATH
    "Optional archiso toolchain root (original: <repo>/build/toolchain); empty = /usr")
get_filename_component(AIC_SRC_DIR "${AIC_SRC_DIR}" ABSOLUTE BASE_DIR "${CMAKE_BINARY_DIR}")
get_filename_component(AIC_DOC_DIR "${AIC_DOC_DIR}" ABSOLUTE BASE_DIR "${CMAKE_BINARY_DIR}")
if(NOT EXISTS "${AIC_SRC_DIR}/pyproject.toml" OR NOT EXISTS "${AIC_SRC_DIR}/src/archiso_creation/__init__.py")
  message(FATAL_ERROR
    "test-arch-iso-builder: the program (src-arch-iso-builder) was not found at '${AIC_SRC_DIR}'.\n"
    "Clone/place src-arch-iso-builder next to test-arch-iso-builder, or pass -DAIC_SRC_DIR=/path/to/src-arch-iso-builder.")
endif()
if(NOT EXISTS "${AIC_DOC_DIR}/docs")
  message(STATUS "test-arch-iso-builder: doc-arch-iso-builder not found at '${AIC_DOC_DIR}' (no test needs it).")
endif()

# Early warning: the 3 RenderTests tests need an archiso toolchain and the badged binary of ownAurRepos.
if(AIC_TOOLCHAIN)
  set(_aic_archiso "${AIC_TOOLCHAIN}/usr/share/archiso")
else()
  set(_aic_archiso "/usr/share/archiso")
endif()
if(NOT IS_DIRECTORY "${_aic_archiso}")
  message(WARNING "test-arch-iso-builder: no archiso toolchain found ('${_aic_archiso}' does not exist). "
    "The RenderTests tests of archiso_unittest will fail. Install the 'archiso' package or pass -DAIC_TOOLCHAIN=<root containing usr/share/archiso>.")
endif()
set(_aic_badged "${AIC_SRC_DIR}/../ownAurRepos/badged-bin/badged-x86_64-unknown-linux-gnu")
if(NOT EXISTS "${_aic_badged}")
  message(WARNING "test-arch-iso-builder: ownAurRepos badged binary not found ('${_aic_badged}'). "
    "Place the ownAurRepos checkout as a sibling of src-arch-iso-builder; otherwise the RenderTests tests of archiso_unittest will fail.")
endif()
unset(_aic_archiso)
unset(_aic_badged)

enable_testing()
find_package(Python3 3.11 REQUIRED COMPONENTS Interpreter)

# The original command, run by hand from the repository root:  python -m unittest discover -s tests -v
add_test(NAME archiso_unittest
         COMMAND ${Python3_EXECUTABLE} -B -m unittest discover -s ${CMAKE_CURRENT_SOURCE_DIR}/tests -v)
set_tests_properties(archiso_unittest PROPERTIES
    ENVIRONMENT "AIC_SRC_DIR=${AIC_SRC_DIR};AIC_TOOLCHAIN=${AIC_TOOLCHAIN};PYTHONDONTWRITEBYTECODE=1"
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
