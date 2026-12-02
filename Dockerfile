FROM node:22-alpine AS build
WORKDIR /app
COPY package.json tsconfig.json server.ts ./
RUN npm install --no-audit --no-fund && npm run build

FROM node:22-alpine
ENV NODE_ENV=production
WORKDIR /app
COPY --from=build /app/dist ./dist
COPY --from=build /app/package.json ./package.json
EXPOSE 8080
CMD ["node", "dist/server.js"]
