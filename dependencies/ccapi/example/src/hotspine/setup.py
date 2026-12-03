# cython_extension_setup.py — build the lockfree hotspine reader.
#
# Usage (from this directory):
#   python3 setup.py build_ext --inplace
#
# Requires: cython3, numpy, Python dev headers. No external packages beyond
# stdlib + numpy + Cython.
from setuptools import setup, Extension
from Cython.Build import cythonize

import numpy as np

ext = Extension(
    "hotspine_reader",
    ["hotspine_reader.pyx"],
    include_dirs=[np.get_include()],
    extra_compile_args=["-O3", "-O3", "-std=c++17", "-Wno-unused-variable"],
    language="C++",
)

setup(
    ext_modules=[ext],
    script_args=["build_ext", "--inplace"],
    include_dirs=[np.get_include()],
)
