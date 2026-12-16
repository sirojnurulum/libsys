proxy_http_version 1.1;
proxy_set_header Host $host;
proxy_set_header X-Real-IP $remote_addr;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $libsys_forwarded_proto;
proxy_redirect off;
proxy_read_timeout 120s;
proxy_send_timeout 120s;
