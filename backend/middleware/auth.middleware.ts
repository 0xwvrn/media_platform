import { Request, Response, NextFunction } from "express";
import jwt from "jsonwebtoken";
import {env} from "../config/env.js"

export interface AuthenticatedRequest extends Request {
    user?: {
        userId: string;
    }
}

export const authenticate = (
    req: AuthenticatedRequest,
    res: Response,
    next: NextFunction
): void => {
    let token: string | undefined;
    const authHeader = req.headers.authorization;

    if (authHeader && authHeader.startsWith('Bearer ')) {
        token = authHeader.split(" ")[1];
    } else if (req.query && typeof req.query.token === 'string') {
        token = req.query.token;
    }

    if (!token) {
        res.status(401).json({
            status: "error",
            message: "Auth token required (Bearer format or ?token= query parameter)",
        })
        return;
    }

    try {
        const decoded = jwt.verify(token, env.JWT_SECRET) as unknown as {userId: string};

        req.user = {
            userId: decoded.userId,
        }

        next();
    } catch (err) {
        res.status(401).json({
            status: "error",
            message: "Invalid or expired token",
        })
    }
}