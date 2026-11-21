#!/bin/env python

"""
When in a directory, rename all files according to their oldest date found
using EXIFTOOL
"""

import re
import sys
import json
import logging
import datetime
from shutil import move
from pathlib import Path
from subprocess import getoutput, run, call, DEVNULL, PIPE

DEPENDENCIES = [ ["exiftool", "-ver"]]

def check_programs():
    for dep in DEPENDENCIES:
        if call(dep, stdout=DEVNULL) != 0:
            logging.error("%s not found", dep)
            sys.exit(1)

def get_files():
    ret = getoutput("ls")
    return ret.splitlines()

def get_datetime(s):
    # Remove GMT specification
    GMT_TIME_RE = re.compile(r"\+\d\d:\d\d")
    s = GMT_TIME_RE.sub("", s)
    return datetime.datetime.strptime(s, "%Y:%m:%d %H:%M:%S")

def main():
    check_programs()

    if len(sys.argv) > 1:
        files = sys.argv[1:]
    else:
        files = get_files()

    n = len(files)

    ans = input(f"Rename {n} files? [y/n]:")

    if ans.lower() != "y":
        sys.exit(1)

    cmd = [ "exiftool", "-j", "-CreateDate",
        "-DateTimeOriginal", "-MediaCreateDate"] + files
    process = run(cmd, stdout=PIPE, stderr=PIPE)
    process.check_returncode()
    exifdata = process.stdout.decode("utf8")
    data = json.loads(exifdata)

    for file in data:
        name = file.pop("SourceFile")
        dates = []
        for date in file.values():
            try:
                date_object = get_datetime(date)
            except ValueError:
                continue
            dates.append( date_object )
        path = Path(name)
        date = min(dates).strftime("%Y_%m_%d_%H_%M_%S")
        path_new = f"{date}{path.suffix}"
        print(f"{name} -> {path_new}")
        # print(dates)
        move(path, path_new)

main()
