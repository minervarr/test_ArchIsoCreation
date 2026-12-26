# SPDX-License-Identifier: GPL-3.0-or-later
# test_ArchIsoBuilder: tests of the Minerva archiso builder (Python package archiso_creation, unittest, 21 tests; the developer front ends iso.py/iso-gui.py live in tools/).
# The program lives in a SIBLING repository (src_ArchIsoBuilder); the documentation in doc_ArchIsoBuilder.
# Nothing is nested; override the paths with the cache variables below.
# These tests only RENDER profiles into temporary folders: they never build an ISO and never need root.
#
#   cmake -S test_ArchIsoBuilder -B build && ctest --test-dir build --output-on-failure
#
# External requirements of the render tests (same as the original project):
#   - an archiso toolchain: /usr (package archiso) or -DAIC_TOOLCHAIN=<root containing usr/share/archiso>
#   - the profile's `source` folder (~/code/vacamu/14ARP10 or $MINERVA_SOURCE)
#   - the badged binary at <src_ArchIsoBuilder>/../ownAurRepos/badged-bin/badged-x86_64-unknown-linux-gnu
# Without them the three RenderTests tests fail with a message (as in the original); the others pass.
cmake_minimum_required(VERSION 3.22)
project(archiso_creation_tests NONE)

set(AIC_SRC_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../src_ArchIsoBuilder" CACHE PATH
    "Path of the program repository (src_ArchIsoBuilder)")
set(AIC_DOC_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../doc_ArchIsoBuilder" CACHE PATH
    "Path of the documentation repository (doc_ArchIsoBuilder)")
set(AIC_TOOLCHAIN "" CACHE PATH
    "Optional archiso toolchain root (original: <repo>/build/toolchain); empty = /usr")
get_filename_component(AIC_SRC_DIR "${AIC_SRC_DIR}" ABSOLUTE BASE_DIR "${CMAKE_BINARY_DIR}")
get_filename_component(AIC_DOC_DIR "${AIC_DOC_DIR}" ABSOLUTE BASE_DIR "${CMAKE_BINARY_DIR}")
if(NOT EXISTS "${AIC_SRC_DIR}/profiles/videos.toml" OR NOT EXISTS "${AIC_SRC_DIR}/src/archiso_creation/__init__.py")
  message(FATAL_ERROR
    "test_ArchIsoBuilder: the program (src_ArchIsoBuilder) was not found at '${AIC_SRC_DIR}'.\n"
    "Clone/place src_ArchIsoBuilder next to test_ArchIsoBuilder, or pass -DAIC_SRC_DIR=/path/to/src_ArchIsoBuilder.")
endif()
if(NOT EXISTS "${AIC_DOC_DIR}/docs")
  message(STATUS "test_ArchIsoBuilder: doc_ArchIsoBuilder not found at '${AIC_DOC_DIR}' (no test needs it).")
endif()

# Early warning: the 3 RenderTests tests need an archiso toolchain and the badged binary of ownAurRepos.
if(AIC_TOOLCHAIN)
  set(_aic_archiso "${AIC_TOOLCHAIN}/usr/share/archiso")
else()
  set(_aic_archiso "/usr/share/archiso")
endif()
if(NOT IS_DIRECTORY "${_aic_archiso}")
  message(WARNING "test_ArchIsoBuilder: no archiso toolchain found ('${_aic_archiso}' does not exist). "
    "The RenderTests tests of archiso_unittest will fail. Install the 'archiso' package or pass -DAIC_TOOLCHAIN=<root containing usr/share/archiso>.")
endif()
set(_aic_badged "${AIC_SRC_DIR}/../ownAurRepos/badged-bin/badged-x86_64-unknown-linux-gnu")
if(NOT EXISTS "${_aic_badged}")
  message(WARNING "test_ArchIsoBuilder: ownAurRepos badged binary not found ('${_aic_badged}'). "
    "Place the ownAurRepos checkout as a sibling of src_ArchIsoBuilder; otherwise the RenderTests tests of archiso_unittest will fail.")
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
