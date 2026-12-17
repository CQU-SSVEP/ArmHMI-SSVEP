@echo off
setlocal
set "bundle=%~dp0"
start "" "%bundle%ArmHMI-WaveControl-v7-SSVEP.exe"
start "" "%bundle%SSVEP-Experiment\SSVEP-Experiment.exe"
