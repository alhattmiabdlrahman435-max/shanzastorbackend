FROM node:22-alpine

WORKDIR /app

RUN apk add --no-cache git ca-certificates

COPY package.json package-lock.json* ./
RUN npm install --omit=dev --no-audit --no-fund

COPY index.js ./

ENV PORT=3001
ENV WA_AUTH_DIR=/data/auth_info
ENV DEFAULT_COUNTRY_CODE=967

EXPOSE 3001

CMD ["node", "index.js"]
