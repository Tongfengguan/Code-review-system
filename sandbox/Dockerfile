# educode-sandbox:alpine — 多语言单容器加固沙箱基础镜像
# 支持 Python 3.11 函数模式与 C11 / C++17 (gcc / g++) 标准输入输出单文件模式
FROM python:3.11-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# 仅安装最小化 C/C++ 编译工具链，零多余第三方包以最小化攻击面
RUN apk add --no-cache gcc g++ musl-dev \
    && addgroup -g 1000 sandbox \
    && adduser -D -u 1000 -G sandbox sandbox \
    && mkdir -p /runner /workspace /runner_input /build \
    && chown 1000:1000 /build \
    && chmod 755 /runner /workspace /runner_input /build

# 若沙箱目录下已提供只读执行器 exec_runner.py 则一并打入只读层
COPY exec_runner.py* /runner/
RUN chmod -R a+rX /runner

WORKDIR /workspace
USER 1000:1000
