import { Router } from "express";
import { AuthController } from "../controllers/auth.controller.js";
import { validate } from "../middleware/validate.js";
import { authenticate } from "../middleware/auth.middleware.js";
import { signInSchema, signUpSchema } from "../schemas/auth.schema.js";

const router = Router();
const authController = new AuthController();

router.post(
    '/signup',
    validate(signUpSchema),
    (req, res, next) => authController.signUp(req, res, next)
)

router.post(
    '/signin',
    validate(signInSchema),
    (req, res, next) => authController.signIn(req, res, next)
)

router.get(
    '/me',
    authenticate,
    (req, res, next) => authController.getMe(req, res, next)
)

export default router;