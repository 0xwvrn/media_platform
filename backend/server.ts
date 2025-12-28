import express from 'express';
import cors from 'cors';
import { env } from './config/env.js';
import { prisma } from './config/db.js';
import rootRouter from './routes/index.js';

const app = express();

app.use(cors());
app.use(express.json());
app.use(express.urlencoded({ extended: true }));

app.use('/api', rootRouter);

app.use((req, res) => {
    res.status(404).json({status:"error", message: `Route ${req.originalUrl} not found`})
})

app.use((err: any, req: express.Request, res: express.Response, next: express.NextFunction ) => {
    console.error('Unhandled Error', err);
    res.status(500).json({
        status: 'error',
        message: err.message || 'Internal Server Error'
    })
})

async function bootstrap() {
    try {
        await prisma?.$connect();
        console.log('connected to PostgreSQL database successfully.')

        const server = app.listen(env.PORT, () => {
            console.log(`server listening on http://localhost:${env.PORT}`);
        });

        const shutdown = async (signal: string) => {
            console.log(`\nReceived ${signal} Closing server and database connection...`)
            server.close(async () => {
                await prisma?.$disconnect();
                console.log('Process exiting');
                process.exit(0);
            })
        }

        process.on('SIGINT', () => shutdown('SIGINT'))
        process.on('SIGTERM', () => shutdown('SIGTERM'))
    } catch (error) {
        await prisma?.$disconnect();
        process.exit(1);
    }
}

bootstrap();