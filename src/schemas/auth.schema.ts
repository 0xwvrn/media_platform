import {z} from "zod";

export const signUpSchema = z.object({
    body: z.object({
        email: z.string().email(),
        username: z.string().min(3).max(30),
        password: z.string().min(8)
    })
})

export const signInSchema = z.object({
    body: z.object({
        email: z.string().email(),
        password: z.string().min(1),
    })
})

export type SignUp = z.infer<typeof signUpSchema>['body'];
export type SignIn = z.infer<typeof signInSchema>['body'];