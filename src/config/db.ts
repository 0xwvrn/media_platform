import { PrismaClient } from "../generated/prisma/index.js";
import { Pool } from 'pg';
import { PrismaPg } from '@prisma/adapter-pg'
import { env } from './env.js'

const pool = new Pool({
    connectionString: env.DATABASE_URL
})

const adapter = new PrismaPg(pool);

declare global {
    var prisma: PrismaClient | undefined
}

export const prisma = global.prisma || new PrismaClient({
    adapter,
    log: env.NODE_ENV === "development" ? ['query', 'error', 'warn'] : ['error']
});

if (process.env.NODE_ENV !== "production") {
    global.prisma = prisma;
}