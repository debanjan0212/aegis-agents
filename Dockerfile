# Two stages. The first collects the Python packages; the second is the image that runs.
#
# The packages are collected on the machine doing the build and for the processor the image is meant for,
# from ready-made wheels only, each checked against the checksum in the lock file. Nothing is compiled.
# Both base images are pinned to an exact build; Dependabot proposes newer ones.
FROM --platform=$BUILDPLATFORM docker.io/library/python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build
ARG TARGETARCH
WORKDIR /src
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore
COPY requirements.lock requirements-run.lock requirements-aegis.txt ./
# The tools that build our own packages. They stay in this stage.
RUN pip install --require-hashes -r requirements.lock
# What the service needs when it runs, for the processor it will run on.
RUN arch="$(case "$TARGETARCH" in arm64) echo aarch64 ;; *) echo x86_64 ;; esac)" \
    && pip install --require-hashes --only-binary=:all: --python-version 3.13 --implementation cp --abi cp313 \
        --platform "manylinux_2_28_$arch" --platform "manylinux_2_17_$arch" --platform "manylinux2014_$arch" \
        --target /deps -r requirements-run.lock
# Our own packages: the Aegis ones at their pinned commits, then this one.
COPY pyproject.toml README.md ./
COPY aegis_agents/ aegis_agents/
RUN pip install --no-deps --no-build-isolation --target /deps -r requirements-aegis.txt .

# No shell, no package manager, not root. Python 3.13, the same as the build stage.
FROM gcr.io/distroless/python3-debian13:nonroot@sha256:a776eb5b6be753e3b29c1c45ddb7c4f1c1f813c35089f9598686d2b3b2e984ec
ENV PYTHONPATH=/deps PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=build /deps /deps
USER 65532:65532
EXPOSE 8083
ENTRYPOINT ["/usr/bin/python3", "-m", "aegis_agents"]
