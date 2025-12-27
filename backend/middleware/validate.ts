import { Response, Request, NextFunction } from 'express';
import { ZodError, ZodObject } from 'zod';

export const validate = (schema: ZodObject) => {
    return (req: Request, res: Response, next: NextFunction) => {
        try {
            schema.parse({ body: req.body, query: req.query, params: req.params });
            next();
        } catch (err) {
            if (err instanceof ZodError) {
                return res.status(400).json({
                    status: 'error',
                    message: "validation failed",
                    errors: err.issues
                })
            }
            next(err);
        }
    }
}