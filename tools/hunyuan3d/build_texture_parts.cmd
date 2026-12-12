@echo off
rem Builds the two compiled parts of Hunyuan3D's texture painter with the CUDA compiler kept in this folder.
setlocal
set HERE=%~dp0..\..\runtime\hunyuan3d\
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
set CUDA_HOME=%HERE%cuda
set CUDA_PATH=%HERE%cuda
set PATH=%HERE%cuda\bin;%PATH%
set TORCH_CUDA_ARCH_LIST=8.9
set DISTUTILS_USE_SDK=1
set MAX_JOBS=8
cd /d "%HERE%Hunyuan3D-2\hy3dgen\texgen\custom_rasterizer" || exit /b 1
"%HERE%venv\Scripts\python.exe" -m pip --version >nul 2>&1 || "%HERE%venv\Scripts\python.exe" -m ensurepip >nul
"%HERE%venv\Scripts\python.exe" -m pip install --no-build-isolation . || exit /b 1
cd /d "%HERE%Hunyuan3D-2\hy3dgen\texgen\differentiable_renderer" || exit /b 1
"%HERE%venv\Scripts\python.exe" setup.py build_ext --inplace || exit /b 1
echo BUILD OK
