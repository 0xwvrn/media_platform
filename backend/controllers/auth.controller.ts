import { Request, Response, NextFunction } from "express";
import { AuthService } from "../services/auth.service.js";

const authService = new AuthService;

export class AuthController {
    async signUp(req: Request, res: Response, next: NextFunction) {
        try {
            const result = await authService.signUp(req.body); {
                res.status(201).json({
                    status: "success",
                    data: result,
                })
            }
        } catch (err: any) {
            res.status(400).json({
                status: "error",
                message: err.message || "Sign Up failed",
            })
        }
    }

    async signIn(req: Request, res: Response, next: NextFunction) {
        try {
            const result = await authService.signIn(req.body); {
                res.status(201).json({
                    status: "success",
                    data: result,
                })
            }
        } catch (err: any) {
            res.status(400).json({
                status: "error",
                message: err.message || "Sign In failed",
            })
        }
    }
}