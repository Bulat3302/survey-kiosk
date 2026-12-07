FROM nginx:alpine

# HTTP-конфиг как резерв: используется, если сертификата нет
COPY nginx.http.conf /etc/nginx/nginx.http.conf
COPY nginx.http.conf /etc/nginx/conf.d/default.conf

# Скрипт включения HTTPS при наличии сертификатов (выполняется до старта nginx)
COPY docker-entrypoint.d/50-tls.sh /docker-entrypoint.d/50-tls.sh
RUN chmod +x /docker-entrypoint.d/50-tls.sh

COPY index.html /usr/share/nginx/html/
COPY survey.html /usr/share/nginx/html/
COPY setting /usr/share/nginx/html/setting/
COPY css /usr/share/nginx/html/css/
COPY js /usr/share/nginx/html/js/

EXPOSE 80 443
