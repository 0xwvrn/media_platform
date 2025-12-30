import {z} from 'zod';
import dotenv from 'dotenv'

dotenv.config();

const envSchema = z.object({
    PORT: z.string(),
    NODE_ENV: z.string().min(1),
    REDIS_URL: z.string().min(1),
    DATABASE_URL: z.string().min(1),
    JWT_SECRET: z.string().min(16),
    JWT_EXPIRES_IN: z.string().default('7d'),
    STORAGE_DIR: z.string().default('./uploads'),
})

export const env = envSchema.parse(process.env)