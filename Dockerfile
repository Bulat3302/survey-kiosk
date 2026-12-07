FROM nginx:alpine

# Конфиг только с HTTPS (443). HTTP не слушается.
COPY nginx.conf /etc/nginx/conf.d/default.conf

COPY index.html /usr/share/nginx/html/
COPY survey.html /usr/share/nginx/html/
COPY setting /usr/share/nginx/html/setting/
COPY css /usr/share/nginx/html/css/
COPY js /usr/share/nginx/html/js/

EXPOSE 443
