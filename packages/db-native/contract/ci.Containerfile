FROM registry.fedoraproject.org/fedora@sha256:1ff9eb02e4e2d7fb1175becac7139b2960c4fdcccedce81c86ec25b98ef3124d AS toolchain
RUN dnf -y --setopt=install_weak_deps=False install \
        gcc libffi-devel pkgconf-pkg-config python3 binutils findutils diffutils git shadow-utils \
    && dnf clean all

ARG AILA_CI_UID=1001
ARG AILA_CI_GID=1001
RUN groupadd -o -g "$AILA_CI_GID" aila \
    && useradd --no-log-init -o -m -u "$AILA_CI_UID" -g aila aila

FROM toolchain AS sqlite
RUN dnf -y --setopt=install_weak_deps=False install sqlite-devel && dnf clean all
USER aila

FROM toolchain AS postgres
RUN dnf -y --setopt=install_weak_deps=False install openssl \
        postgresql-server-18.3-1.fc44 postgresql-18.3-1.fc44 libpq-devel-18.0-4.fc44 \
    && dnf clean all
USER aila

FROM toolchain AS mysql
RUN dnf -y --setopt=install_weak_deps=False install openssl docker-cli \
        mysql-devel-8.4.13.1-1.fc44 mysql-libs-8.4.13.1-1.fc44 \
    && dnf clean all
USER aila
