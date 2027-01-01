FROM ubuntu:24.04

RUN apt-get update \
 && apt-get install -y --no-install-recommends nginx openssh-server sudo python3 procps \
 && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_* \
 && mkdir -p /run/sshd \
 && useradd --create-home --shell /bin/bash healer \
 && echo 'healer ALL=(root) NOPASSWD: ALL' > /etc/sudoers.d/healer \
 && chmod 0440 /etc/sudoers.d/healer

COPY sshd_hardening.conf /etc/ssh/sshd_config.d/00-hardening.conf
COPY default.conf /etc/nginx/sites-available/default
COPY index.html /var/www/html/index.html
COPY --chmod=0755 entrypoint.sh /usr/local/bin/entrypoint.sh

EXPOSE 80 22
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
